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

export interface ExportRow {
  id: string;
  member_label: string;
  export_type: string;
  format: string;
  status: string;
  created_at: string;
}

const TYPE_LABELS: Record<string, string> = {
  savings_statement: "Savings statement",
  loan_statement: "Loan statement",
  share_statement: "Share statement",
  full_record: "Full record",
};

const columns: DataTableProps<ExportRow>["columns"] = [
  { id: "member_label", accessorKey: "member_label", header: "Member" },
  {
    id: "export_type",
    accessorKey: "export_type",
    header: "Type",
    cell: ({ row }) => TYPE_LABELS[row.original.export_type] ?? row.original.export_type,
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
    id: "created_at",
    accessorKey: "created_at",
    header: "Requested",
    cell: ({ row }) => <FormattedDateTime value={row.original.created_at} />,
  },
  {
    id: "download",
    header: "",
    enableSorting: false,
    cell: ({ row }) =>
      row.original.status === "ready" ? (
        <Button asChild variant="secondary" size="sm">
          <a href={`/api/exports/${row.original.id}/download`} download>
            Download
          </a>
        </Button>
      ) : (
        <span className="text-[var(--text-secondary)]">—</span>
      ),
  },
];

function sortRows(
  rows: ExportRow[],
  column: string | null,
  dir: "asc" | "desc",
): ExportRow[] {
  const col = column ?? "created_at";
  const sorted = [...rows].sort((a, b) =>
    String(a[col as keyof ExportRow] ?? "").localeCompare(
      String(b[col as keyof ExportRow] ?? ""),
    ),
  );
  return dir === "desc" ? sorted.reverse() : sorted;
}

export function ExportsListTable({ rows }: { rows: ExportRow[] }) {
  const urlState = useTableUrlState({
    defaultSort: { column: "created_at", direction: "desc" },
    defaultPageSize: 25,
  });

  const sorted = useMemo(
    () => sortRows(rows, urlState.sortColumn, urlState.sortDirection),
    [rows, urlState.sortColumn, urlState.sortDirection],
  );
  const pageRows = useMemo(() => {
    const start = (urlState.page - 1) * urlState.pageSize;
    return sorted.slice(start, start + urlState.pageSize);
  }, [sorted, urlState.page, urlState.pageSize]);

  return (
    <DataTable<ExportRow>
      id="exports-all"
      columns={columns}
      data={pageRows}
      urlState={urlState}
      state={{ totalRows: rows.length, isError: false, isPermissionDenied: false }}
      emptyState={{
        title: "No exports yet",
        description:
          "Member data exports requested across the SACCO will appear here.",
      }}
    />
  );
}
