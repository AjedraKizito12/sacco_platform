// admin/apps/portal/app/(tenant-authed)/members/[id]/exports/page.tsx
import type { MemberExport, MemberOut } from "@sacco/schemas";
import { getTenantPageContext } from "@/auth/server-page-context";
import { RequestExportForm } from "./_components/RequestExportForm";
import { ExportHistoryTable } from "./_components/ExportHistoryTable";

export const metadata = { title: "Member exports" };

export default async function MemberExportsPage({
  params,
}: {
  params: Promise<{ id: string }>;
}) {
  const { id } = await params;
  const { resources } = await getTenantPageContext("reports.export_member");
  const [{ data: member }, { data: exportsList }] = await Promise.all([
    resources.members.get(id) as Promise<{ data?: MemberOut; error?: unknown }>,
    resources.exports.list({ member_id: id }) as Promise<{
      data?: MemberExport[];
      error?: unknown;
    }>,
  ]);

  return (
    <div className="flex flex-col gap-6">
      <div>
        <h1 className="text-[var(--text-h3)] font-semibold">Data exports</h1>
        <p className="text-[var(--text-secondary)]">
          {member ? `${member.full_name} (${member.member_number})` : id}
        </p>
      </div>
      <RequestExportForm memberId={id} />
      <ExportHistoryTable rows={exportsList ?? []} />
    </div>
  );
}
