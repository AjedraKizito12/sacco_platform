"use client";

import { useMemo } from "react";
import {
  Count,
  DataTable,
  type DataTableProps,
  FormattedDateTime,
  useTableUrlState,
} from "@sacco/ui";
import type { DependencyScan } from "@sacco/schemas";

const columns: DataTableProps<DependencyScan>["columns"] = [
  {
    id: "scanned_at",
    accessorKey: "scanned_at",
    header: "Scanned",
    cell: ({ row }) => <FormattedDateTime value={row.original.scanned_at} />,
  },
  { id: "ecosystem", accessorKey: "ecosystem", header: "Ecosystem" },
  { id: "tool", accessorKey: "tool", header: "Tool" },
  {
    id: "vulnerability_count",
    accessorKey: "vulnerability_count",
    header: "Vulnerabilities",
    cell: ({ row }) => <Count value={row.original.vulnerability_count} />,
  },
];

/** Recent scans, newest first; client-side paginated (`scans_` URL keys). */
export function DependencyScanHistoryTable({ scans }: { scans: DependencyScan[] }) {
  const urlState = useTableUrlState({ paramPrefix: "scans_", defaultPageSize: 10 });

  const pageRows = useMemo(() => {
    const start = (urlState.page - 1) * urlState.pageSize;
    return scans.slice(start, start + urlState.pageSize);
  }, [scans, urlState.page, urlState.pageSize]);

  return (
    <DataTable<DependencyScan>
      id="settings-dependency-scan-history"
      columns={columns}
      data={pageRows}
      urlState={urlState}
      state={{ totalRows: scans.length, isError: false, isPermissionDenied: false }}
      emptyState={{ title: "No scans yet", description: "Scans run daily at 03:00 UTC." }}
    />
  );
}
