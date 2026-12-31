import { STAFF_PERMISSIONS, type StaffPermission } from "@sacco/schemas";
import type { CurrentUserShape } from "@/auth/permissions";
import { useCurrentUserStore } from "@/auth/use-current-user";

/** A SACCO staff member as /auth/me describes them: no platform role. */
export function staffUser(
  permissions: readonly StaffPermission[] = STAFF_PERMISSIONS,
  is_admin = false,
): CurrentUserShape {
  return {
    id: "u1",
    email: "a@b.co",
    full_name: "Ada",
    is_active: true,
    is_admin,
    roles: [],
    permissions: [...permissions],
  } as unknown as CurrentUserShape;
}

/** Sign that person in for components that ask who is looking. */
export function signIn(permissions?: readonly StaffPermission[]): void {
  useCurrentUserStore.setState({ user: staffUser(permissions) });
}
