// admin/apps/portal/app/(tenant-authed)/credit/applications/[id]/page.tsx
import type { ReactNode } from "react";
import Link from "next/link";
import { notFound } from "next/navigation";
import {
  Card,
  Count,
  FormattedDateTime,
  MakerCheckerBanner,
  Money,
  StatusBadge,
} from "@sacco/ui";
import type {
  ApprovalRequestOut,
  GuarantorCheckOut,
  LoanApplicationOut,
  LoanProductOut,
  MemberOut,
  SavingsAccountOut,
} from "@sacco/schemas";
import { isLoanApplicationOpen } from "@sacco/schemas";
import { getTenantPageContext } from "@/auth/server-page-context";
import { accountsFor, type GlAccountOption } from "@/lib/gl-accounts";
import { ApplicationActions } from "./_components/ApplicationActions";
import { CancelApplicationButton } from "./_components/CancelApplicationButton";
import {
  RequestPayoutButton,
  type DisbursementAccountChoice,
} from "./_components/RequestPayoutButton";
import { GuarantorsSection } from "./_components/GuarantorsSection";

export const metadata = { title: "Loan application" };

function Row({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="flex justify-between gap-4">
      <span className="text-[var(--text-secondary)]">{label}</span>
      <span className="text-right">{children}</span>
    </div>
  );
}

export default async function LoanApplicationDetailPage({
  params,
}: {
  params: Promise<{ id: string }>;
}) {
  const { id } = await params;
  const { user, resources, can } = await getTenantPageContext("loans.view");

  const { data: application } = await (resources.credit.getApplication(id) as Promise<{
    data?: LoanApplicationOut;
    error?: unknown;
  }>);
  if (!application) notFound();

  const [{ data: guarantorCheck }, { data: members }, { data: product }] =
    await Promise.all([
      resources.credit.checkGuarantors(id) as Promise<{
        data?: GuarantorCheckOut;
        error?: unknown;
      }>,
      resources.members.list({}) as Promise<{ data?: MemberOut[]; error?: unknown }>,
      resources.credit.getProduct(application.loan_product_id) as Promise<{
        data?: LoanProductOut;
        error?: unknown;
      }>,
    ]);

  const isPending = isLoanApplicationOpen(application.status);
  let approvalRequest: ApprovalRequestOut | undefined;
  if (isPending && application.approval_request_id) {
    const { data } = await (resources.makerChecker.getTenant(
      application.approval_request_id,
    ) as Promise<{ data?: ApprovalRequestOut; error?: unknown }>);
    approvalRequest = data;
  }

  // The payout waits for a second person. Only people who may request or approve
  // payouts can see that request.
  let payoutRequest: ApprovalRequestOut | undefined;
  if (application.status === "approved" && can("loans.payout_request", "loans.payout_approve")) {
    const { data } = await (resources.makerChecker.listTenant({
      status: "pending",
      operation_type: "credit.disburse_loan",
    }) as Promise<{ data?: ApprovalRequestOut[]; error?: unknown }>);
    payoutRequest = data?.find((r) => r.payload["application_id"] === id);
  }
  const canRequestPayout = !payoutRequest && can("loans.payout_request");

  // Member-submitted applications carry no payout account; whoever
  // requests the payout picks one. member_savings → the borrower's savings accounts;
  // cash / internal_gl → the ledger accounts that apply.
  let accountChoice: DisbursementAccountChoice | undefined;
  if (
    application.status === "approved" &&
    canRequestPayout &&
    !application.disbursement_account_id
  ) {
    if (application.disbursement_destination === "member_savings") {
      const { data: savings } = await (resources.savings.listAccounts({
        member_id: application.member_id,
      }) as Promise<{ data?: SavingsAccountOut[]; error?: unknown }>);
      accountChoice = {
        label: "Savings account",
        options: (savings ?? []).map((a) => ({ id: a.id, label: a.product_name })),
      };
    } else {
      const { data: gl } = await (resources.ledger.listAccounts({}) as Promise<{
        data?: GlAccountOption[];
        error?: unknown;
      }>);
      accountChoice = {
        label: "Payout GL account",
        options: accountsFor(
          gl ?? [],
          application.disbursement_destination === "cash" ? "cash_payment" : "loan_payout_internal",
        ).map((a) => ({ id: a.id, label: `${a.code} — ${a.name}` })),
      };
    }
  }

  const memberById = new Map((members ?? []).map((m) => [m.id, m]));
  const m = memberById.get(application.member_id);
  const memberLabel = m ? `${m.full_name} (${m.member_number})` : application.member_id;
  // Only an active member other than the borrower can guarantee the loan.
  const memberOptions = (members ?? [])
    .filter((mm) => mm.status === "active" && mm.id !== application.member_id)
    .map((mm) => ({
      id: mm.id,
      full_name: mm.full_name,
      member_number: mm.member_number,
    }));
  const blocked = guarantorCheck?.reason ? { blockedReason: guarantorCheck.reason } : {};

  return (
    <div className="flex flex-col gap-6">
      <div className="flex items-center justify-between">
        <h1 className="text-[var(--text-h3)] font-semibold">
          {product?.name ?? "Loan application"}
        </h1>
        <div className="flex items-center gap-3">
          <StatusBadge entity="loan_application" status={application.status} />
          {application.status === "approved" ? (
            <div className="flex items-start gap-3">
              {can("loans.prepare", "loans.approve") ? (
                <CancelApplicationButton applicationId={id} />
              ) : null}
              {canRequestPayout ? (
                <RequestPayoutButton
                  applicationId={id}
                  {...(accountChoice ? { accountChoice } : {})}
                  {...blocked}
                />
              ) : null}
            </div>
          ) : null}
        </div>
      </div>

      {isPending && approvalRequest ? (
        <MakerCheckerBanner
          approvalRequestId={approvalRequest.id}
          operationLabel="Loan approval"
          requesterName={approvalRequest.requested_by}
          requestedAt={<FormattedDateTime value={approvalRequest.requested_at} />}
          quorumRequired={approvalRequest.required_approvals}
          quorumCurrent={approvalRequest.current_approvals}
          action={
            <ApplicationActions
              applicationId={id}
              canWithdraw={
                approvalRequest.requested_by === user.id && can("loans.prepare")
              }
              canDecide={approvalRequest.can_decide ?? false}
              {...blocked}
            />
          }
        />
      ) : null}

      {payoutRequest ? (
        <MakerCheckerBanner
          approvalRequestId={payoutRequest.id}
          operationLabel="Loan payout"
          requesterName={payoutRequest.requested_by === user.id ? "you" : "another staff member"}
          requestedAt={<FormattedDateTime value={payoutRequest.requested_at} />}
          quorumRequired={payoutRequest.required_approvals}
          quorumCurrent={payoutRequest.current_approvals}
          action={
            <Link
              href={`/approvals/${payoutRequest.id}`}
              className="text-[13px] underline underline-offset-2"
            >
              Review
            </Link>
          }
        />
      ) : null}

      <Card className="flex flex-col gap-3 p-6">
        <h2 className="text-[var(--text-h5)] font-semibold">Details</h2>
        <Row label="Member">{memberLabel}</Row>
        <Row label="Requested amount">
          <Money amount={application.requested_amount} />
        </Row>
        <Row label="Term (periods)">
          <Count value={application.requested_term_periods} />
        </Row>
        <Row label="Purpose">{application.purpose ?? "—"}</Row>
        <Row label="Disbursement destination">{application.disbursement_destination}</Row>
        {application.approved_amount ? (
          <Row label="Approved amount">
            <Money amount={application.approved_amount} />
          </Row>
        ) : null}
        {application.approved_term_periods != null ? (
          <Row label="Approved term">
            <Count value={application.approved_term_periods} />
          </Row>
        ) : null}
        {application.rejection_reason ? (
          <Row label={application.status === "cancelled" ? "Cancellation reason" : "Rejection reason"}>{application.rejection_reason}</Row>
        ) : null}
        {application.decided_at ? (
          <Row label="Decided at">
            <FormattedDateTime value={application.decided_at} />
          </Row>
        ) : null}
      </Card>

      <GuarantorsSection
        applicationId={id}
        check={guarantorCheck}
        members={memberOptions}
        canEdit={isPending && can("loans.prepare")}
      />
    </div>
  );
}
