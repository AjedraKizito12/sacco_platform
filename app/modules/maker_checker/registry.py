from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Callable
    from decimal import Decimal

# Maps operation_type → async executor callable.
# Callable signature: (session: AsyncSession, payload: dict) -> dict
approval_registry: dict[str, Callable[..., Any]] = {}

# operation_type → the staff permission (app/modules/iam/permissions.py) needed to
# approve or reject it, and to request it. SACCO operations must name both:
# ApprovalService refuses to approve one that doesn't. Platform operations have none.
operation_type_permissions: dict[str, str] = {}
request_permissions: dict[str, str] = {}


@dataclass(frozen=True)
class ApprovalTerms:
    """What decides how many people must approve a request."""

    # Money at stake, compared with the SACCO's two-approver amount.
    amount: Decimal | None = None
    # The product's or operation's own rule.
    minimum: int = 1


# operation_type → async (session, payload) -> ApprovalTerms
approval_terms_registry: dict[str, Callable[..., Any]] = {}


class ExecutionBlocked(ValueError):
    """An executor cannot run yet, for a reason staff can put right.

    Unlike any other executor error, it is raised to the approver and nothing is
    recorded: the request stays pending and can be approved again later.
    """


def approval_terms(operation_type: str) -> Any:
    """Decorator: register how to read a request's amount and own minimum.

    ApprovalService.submit() asks this for every request, whoever makes it, so no
    caller can ask for fewer approvers than the rules say.
    """

    def decorator(fn: Callable[..., Any]) -> Callable[..., Any]:
        approval_terms_registry[operation_type] = fn
        return fn

    return decorator


def approval_executor(
    operation_type: str, *, required_permission: str = "", request_permission: str = ""
) -> Any:
    """Decorator: register an async function as the executor for operation_type.

    Usage:
        @approval_executor(
            "savings.withdraw",
            required_permission="savings.withdraw_approve",
            request_permission="savings.withdraw_request",
        )
        async def execute_withdraw(session: AsyncSession, payload: dict) -> dict:
            ...

    The decorated function is called inline when quorum is met.
    """
    def decorator(fn: Callable[..., Any]) -> Callable[..., Any]:
        approval_registry[operation_type] = fn
        if required_permission:
            operation_type_permissions[operation_type] = required_permission
        if request_permission:
            request_permissions[operation_type] = request_permission
        return fn

    return decorator
