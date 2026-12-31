import type { SaccoSupportAccessOut } from "@sacco/schemas";
import { getTenantPageContext } from "@/auth/server-page-context";
import { SupportAccessScreen } from "./_components/SupportAccessScreen";

export const metadata = { title: "Support access" };

export default async function SupportAccessPage() {
  const { resources } = await getTenantPageContext("settings.support_access");
  const { data, error } = await (resources.supportAccess.overview() as Promise<{
    data?: SaccoSupportAccessOut;
    error?: unknown;
  }>);
  if (!data) throw new Error(`Failed to load support access: ${JSON.stringify(error)}`);
  return <SupportAccessScreen data={data} />;
}
