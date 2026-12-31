import type { ApprovalSettingsOut } from "@sacco/schemas";
import { getTenantPageContext } from "@/auth/server-page-context";
import { ApprovalRulesForm } from "./_components/ApprovalRulesForm";

export const metadata = { title: "Approval rules" };

export default async function ApprovalRulesPage() {
  const { resources } = await getTenantPageContext("settings.approval_rules");
  const { data, error } = await (resources.makerChecker.getSettings() as Promise<{
    data?: ApprovalSettingsOut;
    error?: unknown;
  }>);
  if (!data) throw new Error(`Failed to load approval rules: ${JSON.stringify(error)}`);

  return (
    <div className="flex flex-col gap-6">
      <h1 className="text-[var(--text-h3)] font-semibold">Approval rules</h1>
      <ApprovalRulesForm initial={data} />
    </div>
  );
}
