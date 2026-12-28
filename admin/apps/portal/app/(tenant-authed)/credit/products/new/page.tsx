// admin/apps/portal/app/(tenant-authed)/credit/products/new/page.tsx
import type { FeeTypeOut } from "@sacco/schemas";
import { getTenantPageContext, requireSaccoAdmin } from "@/auth/server-page-context";
import { loanFeeTypes } from "@/lib/loan-fee-types";
import type { GlAccountOption } from "@/lib/gl-accounts";
import { CreateProductForm } from "./_components/CreateProductForm";

export const metadata = { title: "Create loan product" };

export default async function NewLoanProductPage() {
  const { user, resources } = await getTenantPageContext();
  requireSaccoAdmin(user);
  const [{ data: accounts }, { data: feeTypes }] = await Promise.all([
    resources.ledger.listAccounts({}) as Promise<{ data?: GlAccountOption[]; error?: unknown }>,
    resources.fees.listTypes({}) as Promise<{ data?: FeeTypeOut[]; error?: unknown }>,
  ]);
  return (
    <CreateProductForm glAccounts={accounts ?? []} feeTypes={loanFeeTypes(feeTypes ?? [])} />
  );
}
