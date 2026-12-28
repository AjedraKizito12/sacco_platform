// admin/apps/portal/app/(tenant-authed)/shares/products/new/page.tsx
import { getTenantPageContext, requireSaccoAdmin } from "@/auth/server-page-context";
import type { GlAccountOption } from "@/lib/gl-accounts";
import { CreateProductForm } from "./_components/CreateProductForm";

export const metadata = { title: "Create share product" };

export default async function NewShareProductPage() {
  const { user, resources } = await getTenantPageContext();
  requireSaccoAdmin(user);
  const { data } = await (resources.ledger.listAccounts({}) as Promise<{
    data?: GlAccountOption[];
    error?: unknown;
  }>);
  return <CreateProductForm glAccounts={data ?? []} />;
}
