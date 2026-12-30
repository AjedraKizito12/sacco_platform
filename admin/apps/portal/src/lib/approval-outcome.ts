// admin/apps/portal/src/lib/approval-outcome.ts
import { toast } from "@sacco/ui";
import type { ApprovalRequestOut } from "@sacco/schemas";

/**
 * Say what an approval really did. The API answers 200 even when the operation
 * could not run (for example the balance has since dropped), or when more
 * approvals are still needed.
 */
export function toastApprovalOutcome(request: ApprovalRequestOut | undefined): void {
  if (request?.status === "execution_failed") {
    const reason = request.execution_result?.["error"];
    toast.error("Approved, but the operation could not run", {
      description: typeof reason === "string" ? reason : "Nothing was changed.",
    });
    return;
  }
  if (request?.status === "pending") {
    toast.success("Approval recorded", { description: "More approvals are needed before it runs." });
    return;
  }
  toast.success("Request approved", { description: "The operation has been executed." });
}
