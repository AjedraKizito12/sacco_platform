"use client";

import { useMemo } from "react";
import {
  Button,
  DataTable,
  type DataTableProps,
  FormattedDateTime,
  StatusBadge,
  useTableUrlState,
} from "@sacco/ui";
import type { MemberExport } from "@sacco/schemas";

const TYPE_LABELS: Record<string, string> = {
  savings_statement: "Savings statement",
  loan_statement: "Loan statement",
  share_statement: "Share statement",
  full_record: "Full record",
};

// Operator download path (keeps the Bearer token server-side). Mirrors
// resources.exports.downloadPath — inlined because this is a client component.
function downloadPath(id: string): string {
  return `/api/exports/${id}/download`;
}

const columns: DataTableProps<MemberExport>["columns"] = [
  {
    id: "created_at",
    accessorKey: "created_at",
    header: "Requested",
    cell: ({ row }) => <FormattedDateTime value={row.original.created_at} />,
  },
  {
    id: "export_type",
    accessorKey: "export_type",
    header: "Type",
    cell: ({ row }) =>
      TYPE_LABELS[row.original.export_type] ?? row.original.export_type,
  },
  {
    id: "format",
    accessorKey: "format",
    header: "Format",
    cell: ({ row }) => row.original.format.toUpperCase(),
  },
  {
    id: "status",
    accessorKey: "status",
    header: "Status",
    cell: ({ row }) => (
      <StatusBadge entity="member_export" status={row.original.status} />
    ),
  },
  {
    id: "download",
    header: "",
    enableSorting: false,
    cell: ({ row }) =>
      row.original.status === "ready" ? (
        <Button asChild variant="secondary" size="sm">
          <a href={downloadPath(row.original.id)} download>
            Download
          </a>
        </Button>
      ) : (
        <span className="text-[var(--text-secondary)]">—</span>
      ),
  },
];

function sortByCreated(rows: MemberExport[], dir: "asc" | "desc"): MemberExport[] {
  const sorted = [...rows].sort((a, b) =>
    a.created_at.localeCompare(b.created_at),
  );
  return dir === "desc" ? sorted.reverse() : sorted;
}

export function ExportHistoryTable({ rows }: { rows: MemberExport[] }) {
  const urlState = useTableUrlState({
    defaultSort: { column: "created_at", direction: "desc" },
    defaultPageSize: 25,
  });

  const sorted = useMemo(
    () => sortByCreated(rows, urlState.sortDirection),
    [rows, urlState.sortDirection],
  );
  const pageRows = useMemo(() => {
    const start = (urlState.page - 1) * urlState.pageSize;
    return sorted.slice(start, start + urlState.pageSize);
  }, [sorted, urlState.page, urlState.pageSize]);

  return (
    <DataTable<MemberExport>
      id="member-exports"
      columns={columns}
      data={pageRows}
      urlState={urlState}
      state={{ totalRows: rows.length, isError: false, isPermissionDenied: false }}
      emptyState={{
        title: "No exports yet",
        description:
          "Request a savings, loan, share, or full-record export above. It generates in the background and appears here when ready.",
      }}
    />
  );
}
