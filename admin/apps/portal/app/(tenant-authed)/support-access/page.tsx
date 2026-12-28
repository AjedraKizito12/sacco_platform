import type { SaccoSupportAccessOut } from "@sacco/schemas";
import { getTenantPageContext, requireSaccoAdmin } from "@/auth/server-page-context";
import { SupportAccessScreen } from "./_components/SupportAccessScreen";

export const metadata = { title: "Support access" };

export default async function SupportAccessPage() {
  const { user, resources } = await getTenantPageContext();
  requireSaccoAdmin(user);
  const { data, error } = await (resources.supportAccess.overview() as Promise<{
    data?: SaccoSupportAccessOut;
    error?: unknown;
  }>);
  if (!data) throw new Error(`Failed to load support access: ${JSON.stringify(error)}`);
  return <SupportAccessScreen data={data} />;
}
