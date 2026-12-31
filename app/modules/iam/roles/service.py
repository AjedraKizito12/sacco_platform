"""RoleService: the only writer of a SACCO's staff roles and who holds them.

The route checks that the caller may manage roles at all. Every method that
changes something also takes ``actor`` and enforces:

* someone who isn't an admin deals only in permissions they hold themselves;
* nobody changes their own roles, or edits a role so that they gain something.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError

from app.core.audit.service import TenantAuditService
from app.modules.iam.permissions import ADMIN_ONLY, ALL, BY_KEY, PermissionDenied, with_needed
from app.modules.iam.roles import access
from app.modules.iam.roles.models import StaffRole, StaffRolePermission, StaffUserRole

if TYPE_CHECKING:
    import uuid
    from collections.abc import Iterable

    from sqlalchemy.ext.asyncio import AsyncSession

    from app.modules.iam.tenant_users.models import TenantUser


class RoleNotFound(Exception):
    """No such role in this SACCO."""


class RoleConflict(Exception):
    """The name is taken, or people still hold the role."""


class UnknownPermission(ValueError):
    """A permission that doesn't exist or can't be put into a role."""


@dataclass
class RoleView:
    id: uuid.UUID
    name: str
    description: str | None
    permissions: list[str]
    holders: int
    created_at: datetime
    updated_at: datetime


class RoleService:
    def __init__(self, session: AsyncSession) -> None:
        self._db = session

    # ── Reading ──────────────────────────────────────────────────────

    async def list_roles(self) -> list[RoleView]:
        roles = (await self._db.scalars(select(StaffRole).order_by(func.lower(StaffRole.name)))).all()
        return [await self._view(role) for role in roles]

    async def get_role(self, role_id: uuid.UUID) -> RoleView:
        return await self._view(await self._role(role_id))

    async def roles_by_user(
        self, user_ids: Iterable[uuid.UUID]
    ) -> dict[uuid.UUID, list[StaffRole]]:
        """Each person's roles, by name. People with none are left out."""
        rows = await self._db.execute(
            select(StaffUserRole.user_id, StaffRole)
            .join(StaffRole, StaffRole.id == StaffUserRole.role_id)
            .where(StaffUserRole.user_id.in_(list(user_ids)))
            .order_by(func.lower(StaffRole.name))
        )
        out: dict[uuid.UUID, list[StaffRole]] = {}
        for user_id, role in rows:
            out.setdefault(user_id, []).append(role)
        return out

    # ── Roles ────────────────────────────────────────────────────────

    async def create_role(
        self, *, actor: TenantUser, name: str, description: str | None, permissions: list[str]
    ) -> RoleView:
        wanted = self._checked(permissions)
        await self._require_holds(actor, wanted)
        role = StaffRole(name=name, description=description)
        await self._save_name(role)
        await self._set_permissions(role.id, wanted)
        await self._audit("staff_roles", role.id, "insert", None, self._state(role, wanted))
        return await self._view(role)

    async def update_role(
        self,
        *,
        actor: TenantUser,
        role_id: uuid.UUID,
        changes: dict[str, Any],
    ) -> RoleView:
        """Change the fields present in ``changes``: name, description, permissions."""
        role = await self._role(role_id, lock=True)
        before = await self._permissions(role.id)
        after = before
        if changes.get("permissions") is not None:
            after = self._checked(changes["permissions"])
        # Renaming a role that outranks you, or taking its powers away, is dealing in
        # permissions you don't hold just as much as adding them is.
        await self._require_holds(actor, before | after)
        await self._require_no_self_gain(actor, role.id, after - before)

        old_state = self._state(role, before)
        if changes.get("name") is not None:
            role.name = changes["name"]
        if "description" in changes:
            role.description = changes["description"]
        new_state = self._state(role, after)
        if new_state == old_state:
            return await self._view(role)
        role.updated_at = datetime.now(UTC)
        await self._save_name(role)
        if after != before:
            await self._set_permissions(role.id, after)
        await self._audit("staff_roles", role.id, "update", old_state, new_state)
        return await self._view(role)

    async def delete_role(self, *, actor: TenantUser, role_id: uuid.UUID) -> None:
        role = await self._role(role_id, lock=True)
        held = await self._permissions(role.id)
        await self._require_holds(actor, held)
        holders = await self._holders(role.id)
        if holders:
            people = "1 person holds" if holders == 1 else f"{holders} people hold"
            raise RoleConflict(f"{people} this role. Give them another role first.")
        await self._audit("staff_roles", role.id, "delete", self._state(role, held), None)
        await self._db.delete(role)
        await self._db.flush()

    # ── Who holds what ───────────────────────────────────────────────

    async def set_user_roles(
        self, *, actor: TenantUser, user: TenantUser, role_ids: Iterable[uuid.UUID]
    ) -> list[StaffRole]:
        """Make ``role_ids`` the person's whole set of roles."""
        if actor.id == user.id:
            raise PermissionDenied("You can't change your own roles. Ask another admin.")
        wanted = set(role_ids)
        current = {r.id: r for r in (await self.roles_by_user([user.id])).get(user.id, [])}
        # Locked in id order: a permission can't slip into a role while it is handed out.
        roles = {
            r.id: r
            for r in await self._db.scalars(
                select(StaffRole)
                .where(StaffRole.id.in_(wanted | set(current)))
                .order_by(StaffRole.id)
                .with_for_update()
            )
        }
        if wanted - set(roles):
            raise RoleNotFound("One of these roles no longer exists")
        changed = wanted ^ set(current)
        if changed:
            touched: frozenset[str] = frozenset()
            for role_id in changed:
                touched |= await self._permissions(role_id)
            await self._require_holds(actor, touched)
            await self._db.execute(
                delete(StaffUserRole).where(
                    StaffUserRole.user_id == user.id,
                    StaffUserRole.role_id.in_(set(current) - wanted),
                )
            )
            for role_id in wanted - set(current):
                self._db.add(StaffUserRole(user_id=user.id, role_id=role_id))
            await self._db.flush()
            await self._audit(
                "staff_user_roles", user.id, "update",
                {"person": user.email, "roles": sorted(r.name for r in current.values())},
                {"person": user.email, "roles": sorted(roles[i].name for i in wanted)},
            )
        return sorted((roles[i] for i in wanted), key=lambda r: r.name.lower())

    async def give_first_roles(
        self, *, actor: TenantUser, user: TenantUser, role_ids: Iterable[uuid.UUID]
    ) -> None:
        """Roles named while adding a person. Adding staff alone doesn't allow this."""
        if "staff.manage_roles" not in await access.permissions_of(self._db, actor):
            raise PermissionDenied.missing("staff.manage_roles")
        await self.set_user_roles(actor=actor, user=user, role_ids=role_ids)

    # ── Rules ────────────────────────────────────────────────────────

    @staticmethod
    def _checked(keys: Iterable[str]) -> frozenset[str]:
        wanted = frozenset(keys)
        unknown = wanted - ALL
        if unknown:
            raise UnknownPermission(f"Unknown permission: {', '.join(sorted(unknown))}")
        if wanted & ADMIN_ONLY:
            labels = ", ".join(sorted(BY_KEY[k].label for k in wanted & ADMIN_ONLY))
            raise UnknownPermission(f"Only the SACCO admin can hold this: {labels}")
        return with_needed(wanted)

    async def _require_holds(self, actor: TenantUser, keys: frozenset[str]) -> None:
        if actor.is_admin:
            return
        missing = keys - await access.permissions_of(self._db, actor)
        if missing:
            labels = ", ".join(sorted(BY_KEY[k].label for k in missing if k in BY_KEY))
            raise PermissionDenied(
                f"You can only give out what you can do yourself. You don't have: {labels}."
            )

    async def _require_no_self_gain(
        self, actor: TenantUser, role_id: uuid.UUID, added: frozenset[str]
    ) -> None:
        holds_it = await self._db.scalar(
            select(StaffUserRole.id).where(
                StaffUserRole.role_id == role_id, StaffUserRole.user_id == actor.id
            )
        )
        if holds_it is None:
            return
        gained = added - await access.permissions_of(self._db, actor)
        if gained:
            labels = ", ".join(sorted(BY_KEY[k].label for k in gained))
            raise PermissionDenied(
                f"You hold this role, so this would add to your own permissions: {labels}. "
                "Ask another admin."
            )

    # ── Rows ─────────────────────────────────────────────────────────

    async def _role(self, role_id: uuid.UUID, *, lock: bool = False) -> StaffRole:
        q = select(StaffRole).where(StaffRole.id == role_id)
        role = await self._db.scalar(q.with_for_update() if lock else q)
        if role is None:
            raise RoleNotFound("Role not found")
        return role

    async def _permissions(self, role_id: uuid.UUID) -> frozenset[str]:
        return frozenset(
            await self._db.scalars(
                select(StaffRolePermission.permission).where(StaffRolePermission.role_id == role_id)
            )
        )

    async def _holders(self, role_id: uuid.UUID) -> int:
        return int(
            await self._db.scalar(
                select(func.count()).where(StaffUserRole.role_id == role_id)
            )
            or 0
        )

    async def _save_name(self, role: StaffRole) -> None:
        try:
            async with self._db.begin_nested():
                self._db.add(role)
                await self._db.flush()
        except IntegrityError as exc:
            raise RoleConflict("There is already a role with this name") from exc

    async def _set_permissions(self, role_id: uuid.UUID, keys: frozenset[str]) -> None:
        await self._db.execute(
            delete(StaffRolePermission).where(StaffRolePermission.role_id == role_id)
        )
        self._db.add_all(
            [StaffRolePermission(role_id=role_id, permission=key) for key in sorted(keys)]
        )
        await self._db.flush()

    async def _view(self, role: StaffRole) -> RoleView:
        return RoleView(
            id=role.id,
            name=role.name,
            description=role.description,
            permissions=sorted(await self._permissions(role.id)),
            holders=await self._holders(role.id),
            created_at=role.created_at,
            updated_at=role.updated_at,
        )

    @staticmethod
    def _state(role: StaffRole, permissions: frozenset[str]) -> dict[str, Any]:
        return {
            "name": role.name,
            "description": role.description,
            "permissions": sorted(permissions),
        }

    async def _audit(
        self,
        table: str,
        record_id: uuid.UUID,
        operation: str,
        before: dict[str, Any] | None,
        after: dict[str, Any] | None,
    ) -> None:
        await TenantAuditService(self._db).record_as_current_actor(
            table_name=table,
            record_id=record_id,
            operation=operation,
            before_state=before,
            after_state=after,
        )


