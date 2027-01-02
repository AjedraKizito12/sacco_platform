import Link from "next/link";
import { FormattedDateTime, MakerCheckerBanner } from "@sacco/ui";
import type { ApprovalRequestOut } from "@sacco/schemas";

const STATUS_LABELS: Record<string, string> = {
  active: "Active",
  suspended: "Suspended",
  exited: "Exited",
};

/**
 * One banner per change to this member still waiting for a second person. Until they
 * approve it the old value stays, which looks like nothing happened.
 */
export function PendingStatusChanges({
  memberId,
  requests,
  currentUserId,
}: {
  memberId: string;
  requests: ApprovalRequestOut[];
  currentUserId: string;
}) {
  return requests
    .filter((r) => r.status === "pending" && r.payload["member_id"] === memberId)
    .map((r) => {
      const status = r.payload["new_status"];
      const label =
        typeof status === "string"
          ? `Status change to ${STATUS_LABELS[status] ?? status}`
          : "Correction of identity details";
      return (
        <MakerCheckerBanner
          key={r.id}
          approvalRequestId={r.id}
          operationLabel={label}
          requesterName={r.requested_by === currentUserId ? "you" : "another staff member"}
          requestedAt={<FormattedDateTime value={r.requested_at} />}
          quorumRequired={r.required_approvals}
          quorumCurrent={r.current_approvals}
          action={
            <Link href={`/approvals/${r.id}`} className="text-[13px] underline underline-offset-2">
              Review
            </Link>
          }
        />
      );
    });
}
