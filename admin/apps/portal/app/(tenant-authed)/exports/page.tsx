// admin/apps/portal/app/(tenant-authed)/exports/page.tsx
import type { MemberExport, MemberOut } from "@sacco/schemas";
import { getTenantPageContext } from "@/auth/server-page-context";
import { ExportsListTable, type ExportRow } from "./_components/ExportsListTable";

export const metadata = { title: "Exports" };

export default async function ExportsPage() {
  const { resources } = await getTenantPageContext("reports.export_member");
  const [{ data: exportsList }, { data: members }] = await Promise.all([
    resources.exports.list({}) as Promise<{ data?: MemberExport[]; error?: unknown }>,
    resources.members.list({}) as Promise<{ data?: MemberOut[]; error?: unknown }>,
  ]);

  const byId = new Map((members ?? []).map((m) => [m.id, m]));
  const rows: ExportRow[] = (exportsList ?? []).map((e) => {
    const m = byId.get(e.member_id);
    return {
      id: e.id,
      member_label: m ? `${m.full_name} (${m.member_number})` : e.member_id,
      export_type: e.export_type,
      format: e.format,
      status: e.status,
      created_at: e.created_at,
    };
  });

  return (
    <div className="flex flex-col gap-6">
      <h1 className="text-[var(--text-h3)] font-semibold">Member data exports</h1>
      <ExportsListTable rows={rows} />
    </div>
  );
}
