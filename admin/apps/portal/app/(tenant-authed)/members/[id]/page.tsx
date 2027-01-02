// admin/apps/portal/app/(tenant-authed)/members/[id]/page.tsx
import type { ReactNode } from "react";
import { notFound } from "next/navigation";
import { Card, FormattedDate, StatusBadge } from "@sacco/ui";
import type {
  ApprovalRequestOut,
  LoanOut,
  MemberKycOut,
  MemberOut,
  SavingsAccountOut,
  ShareAccountListItemOut,
} from "@sacco/schemas";
import { getTenantPageContext } from "@/auth/server-page-context";
import { KycCompletionCard } from "@/components/kyc/KycCompletionCard";
import { ChangeMemberStatusButton } from "./_components/ChangeMemberStatusButton";
import { CorrectIdentityButton, EditContactButton } from "./_components/EditMemberDetails";
import { PendingStatusChanges } from "./_components/PendingStatusChanges";
import { PortalAccessCard } from "./_components/PortalAccessCard";
import { MemberSavingsSection } from "./_components/MemberSavingsSection";
import { MemberSharesSection } from "./_components/MemberSharesSection";
import { MemberLoansSection } from "./_components/MemberLoansSection";

export const metadata = { title: "Member" };

function Row({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="flex justify-between gap-4">
      <span className="text-[var(--text-secondary)]">{label}</span>
      <span className="text-right">{children}</span>
    </div>
  );
}

function dash(value: string | null): ReactNode {
  return value && value.length > 0 ? value : "—";
}

function dateOrDash(value: string | null): ReactNode {
  return value ? <FormattedDate value={value} /> : "—";
}

export default async function MemberDetailPage({
  params,
}: {
  params: Promise<{ id: string }>;
}) {
  const { id } = await params;
  const { user, resources, slug, can } = await getTenantPageContext("members.view");
  const [
    { data },
    { data: accounts },
    { data: shareAccounts },
    { data: loans },
    { data: kyc },
    { data: statusChanges },
    { data: identityChanges },
  ] = await Promise.all([
      resources.members.get(id) as Promise<{ data?: MemberOut; error?: unknown }>,
      resources.savings.listAccounts({ member_id: id }) as Promise<{
        data?: SavingsAccountOut[];
        error?: unknown;
      }>,
      resources.shares.listAccounts({ member_id: id }) as Promise<{
        data?: ShareAccountListItemOut[];
        error?: unknown;
      }>,
      resources.credit.listLoans({ member_id: id }) as Promise<{
        data?: LoanOut[];
        error?: unknown;
      }>,
      resources.members.getKyc(id) as Promise<{
        data?: MemberKycOut;
        error?: unknown;
      }>,
      resources.makerChecker.listTenant({
        status: "pending",
        operation_type: "members.change_status",
      }) as Promise<{ data?: ApprovalRequestOut[]; error?: unknown }>,
      resources.makerChecker.listTenant({
        status: "pending",
        operation_type: "members.change_identity",
      }) as Promise<{ data?: ApprovalRequestOut[]; error?: unknown }>,
    ]);
  if (!data) notFound();
  // Kept as they were: the API refuses changes to someone who has left.
  const left = data.status === "exited";

  return (
    <div className="flex flex-col gap-6">
      <div className="flex items-center justify-between">
        <div className="flex flex-col gap-1">
          <h1 className="text-[var(--text-h3)] font-semibold">{data.full_name}</h1>
          <span className="text-[var(--text-secondary)]">{data.member_number}</span>
        </div>
        {can("members.status_request") ? (
          <ChangeMemberStatusButton memberId={data.id} currentStatus={data.status} />
        ) : null}
      </div>

      <PendingStatusChanges
        memberId={data.id}
        requests={[...(statusChanges ?? []), ...(identityChanges ?? [])]}
        currentUserId={user.id}
      />

      <Card className="flex flex-col gap-3 p-6">
        <div className="flex items-center justify-between gap-4">
          <h2 className="text-[var(--text-h5)] font-semibold">Identity</h2>
          {can("members.identity_request") && !left ? <CorrectIdentityButton member={data} /> : null}
        </div>
        <Row label="Member #">{data.member_number}</Row>
        <Row label="Full name">{data.full_name}</Row>
        <Row label="Date of birth">{dateOrDash(data.date_of_birth)}</Row>
        <Row label="Gender">{data.gender}</Row>
        <Row label="Status">
          <StatusBadge entity="member" status={data.status} />
        </Row>
        <Row label="Joined">{dateOrDash(data.joined_at)}</Row>
      </Card>

      <Card className="flex flex-col gap-3 p-6">
        <div className="flex items-center justify-between gap-4">
          <h2 className="text-[var(--text-h5)] font-semibold">Contact</h2>
          {can("members.edit") && !left ? <EditContactButton member={data} /> : null}
        </div>
        <Row label="Phone">{dash(data.phone)}</Row>
        <Row label="Email">{dash(data.email)}</Row>
        <Row label="Physical address">{dash(data.physical_address)}</Row>
        <Row label="Next of kin name">{dash(data.next_of_kin_name)}</Row>
        <Row label="Next of kin phone">{dash(data.next_of_kin_phone)}</Row>
        <Row label="Occupation">{dash(data.occupation)}</Row>
      </Card>

      <Card className="flex flex-col gap-3 p-6">
        <h2 className="text-[var(--text-h5)] font-semibold">KYC</h2>
        <Row label="National ID number">{dash(data.national_id_number)}</Row>
        <Row label="ID document type">{dash(data.id_document_type)}</Row>
        <Row label="ID document number">{dash(data.id_document_number)}</Row>
        <Row label="ID issued">{dateOrDash(data.id_issued_date)}</Row>
        <Row label="ID expiry">{dateOrDash(data.id_expiry_date)}</Row>
      </Card>

      {can("members.portal_access") ? <PortalAccessCard member={data} slug={slug} /> : null}

      {kyc ? <KycCompletionCard completion={kyc.completion} /> : null}

      {can("savings.view") ? (
        <MemberSavingsSection
          memberId={data.id}
          accounts={accounts ?? []}
          canOpen={can("savings.open_account")}
        />
      ) : null}
      {can("shares.view") ? (
        <MemberSharesSection
          memberId={data.id}
          accounts={shareAccounts ?? []}
          canOpen={can("shares.open_account")}
        />
      ) : null}
      {can("loans.view") ? <MemberLoansSection loans={loans ?? []} /> : null}
    </div>
  );
}
