// admin/apps/portal/app/(tenant-authed)/fees/types/new/page.tsx
import { getTenantPageContext, requireSaccoAdmin } from "@/auth/server-page-context";
import type { GlAccountOption } from "@/lib/gl-accounts";
import { CreateFeeTypeForm } from "./_components/CreateFeeTypeForm";

export const metadata = { title: "Create fee type" };

export default async function NewFeeTypePage() {
  const { user, resources } = await getTenantPageContext();
  requireSaccoAdmin(user);
  const { data } = await (resources.ledger.listAccounts({}) as Promise<{
    data?: GlAccountOption[];
    error?: unknown;
  }>);
  return <CreateFeeTypeForm glAccounts={data ?? []} />;
}
