"use client";

import { useMemo } from "react";
import Link from "next/link";
import {
  DataTable,
  type DataTableProps,
  FormattedDateTime,
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
  StatusBadge,
  useTableUrlState,
} from "@sacco/ui";
import { SECURITY_INCIDENT_STATUSES, type SecurityIncident } from "@sacco/schemas";
import { SEVERITY_LABEL } from "./severity";

const columns: DataTableProps<SecurityIncident>["columns"] = [
  {
    id: "title",
    accessorKey: "title",
    header: "Title",
    enableSorting: false,
    cell: ({ row }) => (
      <Link
        href={`/platform/security/incidents/${row.original.id}`}
        className="font-medium text-[var(--text-link)]"
      >
        {row.original.title}
      </Link>
    ),
  },
  {
    id: "severity",
    accessorKey: "severity",
    header: "Severity",
    enableSorting: false,
    cell: ({ row }) => SEVERITY_LABEL[row.original.severity],
  },
  {
    id: "status",
    accessorKey: "status",
    header: "Status",
    enableSorting: false,
    cell: ({ row }) => <StatusBadge entity="security_incident" status={row.original.status} />,
  },
  {
    id: "detected_at",
    accessorKey: "detected_at",
    header: "Detected",
    enableSorting: false,
    cell: ({ row }) => <FormattedDateTime value={row.original.detected_at} />,
  },
];

/**
 * The incident log. The status filter (`f_status`) is applied server-side by
 * the page (the API's `?status=`); the API returns the whole filtered list
 * (newest detection first, no limit/offset), so paging is client-side.
 */
export function IncidentsTable({
  incidents,
  loadError = false,
}: {
  incidents: SecurityIncident[];
  loadError?: boolean;
}) {
  const urlState = useTableUrlState({
    shallow: false,
    defaultPageSize: 25,
    filterKeys: ["status"],
  });

  const pageRows = useMemo(() => {
    const start = (urlState.page - 1) * urlState.pageSize;
    return incidents.slice(start, start + urlState.pageSize);
  }, [incidents, urlState.page, urlState.pageSize]);

  return (
    <DataTable<SecurityIncident>
      id="platform-security-incidents"
      columns={columns}
      data={pageRows}
      urlState={urlState}
      state={{ totalRows: incidents.length, isError: loadError, isPermissionDenied: false }}
      emptyState={{
        title: "No security incidents",
        description: "Incidents logged by platform admins appear here.",
      }}
      filterSlot={
        <Select
          value={urlState.filters["status"] ?? "all"}
          onValueChange={(v) => urlState.setFilter("status", v === "all" ? null : v)}
        >
          <SelectTrigger className="w-44" aria-label="Filter by status">
            <SelectValue placeholder="All statuses" />
          </SelectTrigger>
          <SelectContent>
            <SelectItem value="all">All statuses</SelectItem>
            {SECURITY_INCIDENT_STATUSES.map((s) => (
              <SelectItem key={s} value={s}>
                {s}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
      }
    />
  );
}
