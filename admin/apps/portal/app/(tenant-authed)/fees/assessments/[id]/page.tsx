// admin/apps/portal/app/(tenant-authed)/fees/assessments/[id]/page.tsx
import type { ReactNode } from "react";
import Link from "next/link";
import { notFound } from "next/navigation";
import {
  Card,
  FormattedDate,
  FormattedDateTime,
  MakerCheckerBanner,
  Money,
  StatusBadge,
} from "@sacco/ui";
import type { ApprovalRequestOut, FeeAssessmentDetailOut, FeeTypeOut } from "@sacco/schemas";
import { getTenantPageContext } from "@/auth/server-page-context";
import type { GlAccountOption } from "@/lib/gl-accounts";
import { CollectionsTable } from "./_components/CollectionsTable";
import { RecordCollectionButton } from "./_components/RecordCollectionButton";
import { RequestWaiverButton } from "./_components/RequestWaiverButton";

export const metadata = { title: "Fee assessment" };

function Row({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="flex justify-between gap-4">
      <span className="text-[var(--text-secondary)]">{label}</span>
      <span className="text-right">{children}</span>
    </div>
  );
}

export default async function FeeAssessmentDetailPage({
  params,
}: {
  params: Promise<{ id: string }>;
}) {
  const { id } = await params;
  const { resources, can, user } = await getTenantPageContext("fees.view");

  const { data: assessment } = await (resources.fees.getAssessment(id) as Promise<{
    data?: FeeAssessmentDetailOut;
    error?: unknown;
  }>);
  if (!assessment) notFound();

  const [{ data: feeType }, { data: accounts }] = await Promise.all([
    resources.fees.getType(assessment.fee_type_id) as Promise<{
      data?: FeeTypeOut;
      error?: unknown;
    }>,
    resources.ledger.listAccounts({}) as Promise<{
      data?: GlAccountOption[];
      error?: unknown;
    }>,
  ]);

  let waiver: ApprovalRequestOut | undefined;
  if (assessment.waiver_request_id) {
    ({ data: waiver } = await (resources.makerChecker.getTenant(
      assessment.waiver_request_id,
    ) as Promise<{ data?: ApprovalRequestOut; error?: unknown }>));
  }
  const forLoan = assessment.target_type === "loan";

  return (
    <div className="flex flex-col gap-6">
      <div className="flex items-center justify-between">
        <div className="flex items-center gap-3">
          <h1 className="text-[var(--text-h3)] font-semibold">
            {feeType?.name ?? "Fee assessment"}
          </h1>
          <StatusBadge entity="fee_assessment" status={assessment.status} />
        </div>
        <div className="flex items-center gap-2">
          {assessment.can_waive ? (
            <RequestWaiverButton assessmentId={id} owed={assessment.owed} forLoan={forLoan} />
          ) : null}
          {can("fees.collect") ? (
            <RecordCollectionButton
              assessmentId={id}
              status={assessment.status}
              glAccounts={accounts ?? []}
            />
          ) : null}
        </div>
      </div>

      {waiver ? (
        <MakerCheckerBanner
          approvalRequestId={waiver.id}
          operationLabel={forLoan ? "Penalty waiver" : "Fee waiver"}
          requesterName={waiver.requested_by === user.id ? "you" : "another staff member"}
          requestedAt={<FormattedDateTime value={waiver.requested_at} />}
          quorumRequired={waiver.required_approvals}
          quorumCurrent={waiver.current_approvals}
          action={
            <Link
              href={`/approvals/${waiver.id}`}
              className="text-[13px] underline underline-offset-2"
            >
              Review
            </Link>
          }
        />
      ) : null}

      <Card className="flex flex-col gap-3 p-6">
        <h2 className="text-[var(--text-h5)] font-semibold">Details</h2>
        <Row label="Target">{assessment.target_type} · {assessment.target_id}</Row>
        <Row label="Amount"><Money amount={assessment.amount} /></Row>
        <Row label="Still owed"><Money amount={assessment.owed} /></Row>
        <Row label="Period start"><FormattedDate value={assessment.period_start} /></Row>
        <Row label="Period end">
          {assessment.period_end ? <FormattedDate value={assessment.period_end} /> : "—"}
        </Row>
        <Row label="Assessed"><FormattedDateTime value={assessment.assessed_at} /></Row>
        <Row label="Due">
          {assessment.due_at ? <FormattedDate value={assessment.due_at} /> : "—"}
        </Row>
        <Row label="Paid">
          {assessment.paid_at ? <FormattedDate value={assessment.paid_at} /> : "—"}
        </Row>
        {assessment.waiver_request_id && !waiver ? (
          <Row label="Waiver">Asked for, waiting for approval</Row>
        ) : null}
        {assessment.waived_amount ? (
          <Row label="Waived"><Money amount={assessment.waived_amount} /></Row>
        ) : null}
        {assessment.waived_at ? (
          <Row label="Waived on"><FormattedDate value={assessment.waived_at} /></Row>
        ) : null}
        {assessment.waiver_reason ? (
          <Row label="Waiver reason">{assessment.waiver_reason}</Row>
        ) : null}
        {assessment.waiver_journal_entry_id && can("ledger.view") ? (
          <Row label="Waiver in the ledger">
            <Link
              href={`/ledger/journal-entries/${assessment.waiver_journal_entry_id}`}
              className="text-[var(--text-link)]"
            >
              View entry
            </Link>
          </Row>
        ) : null}
      </Card>

      <div className="flex flex-col gap-3">
        <h2 className="text-[var(--text-h5)] font-semibold">Collections</h2>
        <CollectionsTable rows={assessment.collections} />
      </div>
    </div>
  );
}
