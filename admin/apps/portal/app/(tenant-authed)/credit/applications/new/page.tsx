// admin/apps/portal/app/(tenant-authed)/credit/applications/new/page.tsx
import type { LoanProductOut, MemberOut } from "@sacco/schemas";
import { getTenantPageContext } from "@/auth/server-page-context";
import type { GlAccountOption } from "@/lib/gl-accounts";
import {
  CreateApplicationForm,
  type MemberOption,
  type ProductOption,
} from "./_components/CreateApplicationForm";

export const metadata = { title: "New loan application" };

export default async function NewLoanApplicationPage({
  searchParams,
}: {
  searchParams: Promise<{ member_id?: string }>;
}) {
  const sp = await searchParams;
  const { resources } = await getTenantPageContext("loans.prepare");
  const [{ data: members }, { data: products }, { data: accounts }] =
    await Promise.all([
      resources.members.list({}) as Promise<{ data?: MemberOut[]; error?: unknown }>,
      resources.credit.listProducts({}) as Promise<{
        data?: LoanProductOut[];
        error?: unknown;
      }>,
      resources.ledger.listAccounts({}) as Promise<{
        data?: GlAccountOption[];
        error?: unknown;
      }>,
    ]);

  const memberOptions: MemberOption[] = (members ?? []).map((m) => ({
    id: m.id,
    full_name: m.full_name,
    member_number: m.member_number,
  }));
  const productOptions: ProductOption[] = (products ?? []).map((p) => ({
    id: p.id,
    name: p.name,
    disbursement_destinations: p.disbursement_destinations,
  }));

  return (
    <CreateApplicationForm
      members={memberOptions}
      products={productOptions}
      glAccounts={accounts ?? []}
      {...(sp.member_id ? { defaultMemberId: sp.member_id } : {})}
    />
  );
}
