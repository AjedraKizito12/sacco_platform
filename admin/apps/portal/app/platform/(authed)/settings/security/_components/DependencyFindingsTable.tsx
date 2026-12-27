"use client";

import { useMemo } from "react";
import { DataTable, type DataTableProps, useTableUrlState } from "@sacco/ui";
import type { DependencyFinding } from "@sacco/schemas";

type FindingRow = DependencyFinding & { id: string };

const columns: DataTableProps<FindingRow>["columns"] = [
  {
    id: "package",
    accessorKey: "package",
    header: "Package",
    cell: ({ row }) => <span className="font-mono text-[12px]">{row.original.package}</span>,
  },
  {
    id: "installed_version",
    accessorKey: "installed_version",
    header: "Installed",
    cell: ({ row }) => (
      <span className="font-mono text-[12px]">{row.original.installed_version}</span>
    ),
  },
  {
    id: "advisory_id",
    accessorKey: "advisory_id",
    header: "Advisory",
    cell: ({ row }) => (
      <span className="font-mono text-[12px]">{row.original.advisory_id}</span>
    ),
  },
  {
    id: "fix_versions",
    header: "Fixed in",
    cell: ({ row }) =>
      row.original.fix_versions.length > 0 ? (
        <span className="font-mono text-[12px]">{row.original.fix_versions.join(", ")}</span>
      ) : (
        <span className="text-[var(--text-tertiary)]">No fix yet</span>
      ),
  },
  {
    id: "description",
    header: "Description",
    // Plain text only (contract E): advisory text is external and may contain
    // HTML/markdown — it is interpolated, never parsed.
    cell: ({ row }) => (
      <p className="line-clamp-3 max-w-[60ch] whitespace-pre-line text-[12px] text-[var(--text-secondary)]">
        {row.original.description}
      </p>
    ),
  },
];

/** The latest scan's advisories; client-side paginated (`findings_` URL keys). */
export function DependencyFindingsTable({ findings }: { findings: DependencyFinding[] }) {
  const urlState = useTableUrlState({ paramPrefix: "findings_", defaultPageSize: 25 });

  const rows = useMemo<FindingRow[]>(
    () =>
      findings.map((f, i) => ({ ...f, id: `${i}:${f.package}:${f.advisory_id}` })),
    [findings],
  );
  const pageRows = useMemo(() => {
    const start = (urlState.page - 1) * urlState.pageSize;
    return rows.slice(start, start + urlState.pageSize);
  }, [rows, urlState.page, urlState.pageSize]);

  return (
    <DataTable<FindingRow>
      id="settings-dependency-findings"
      columns={columns}
      data={pageRows}
      urlState={urlState}
      state={{ totalRows: rows.length, isError: false, isPermissionDenied: false }}
      emptyState={{
        title: "No known vulnerabilities",
        description: "The latest scan found no advisories for installed Python packages.",
      }}
    />
  );
}
