import type { MemberExport } from "@sacco/schemas";
import { getMemberPageContext } from "@/auth/server-page-context";
import { MemberRequestExportForm } from "./_components/MemberRequestExportForm";
import { MemberExportHistoryTable } from "./_components/MemberExportHistoryTable";

export const metadata = { title: "Your exports" };

export default async function MemberExportsPage() {
  const { resources } = await getMemberPageContext();
  const res = (await resources.exports.memberList()) as {
    data?: MemberExport[];
    error?: unknown;
  };
  const rows = res.data ?? [];

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-[length:var(--text-h4)] font-semibold">Your data exports</h1>
        <p className="text-[var(--text-secondary)]">
          Download a copy of your savings, loans, shares, or full record as PDF,
          Excel, or CSV. Exports generate in the background and are available for
          30 days.
        </p>
      </div>
      <MemberRequestExportForm />
      <MemberExportHistoryTable rows={rows} />
    </div>
  );
}
