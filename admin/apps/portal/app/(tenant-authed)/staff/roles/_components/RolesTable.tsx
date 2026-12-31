"use client";

import { useMemo } from "react";
import Link from "next/link";
import { Count, DataTable, type DataTableProps, useTableUrlState } from "@sacco/ui";
import type { StaffRoleOut } from "@sacco/schemas";

const columns: DataTableProps<StaffRoleOut>["columns"] = [
  {
    id: "name",
    accessorKey: "name",
    header: "Role",
    cell: ({ row }) => (
      <Link href={`/staff/roles/${row.original.id}`} className="font-medium text-[var(--text-link)]">
        {row.original.name}
      </Link>
    ),
  },
  {
    id: "description",
    accessorKey: "description",
    header: "What it is for",
    enableSorting: false,
    cell: ({ row }) => row.original.description ?? "—",
  },
  {
    id: "holders",
    accessorKey: "holders",
    header: "People",
    cell: ({ row }) => <Count value={row.original.holders} />,
  },
];

export function RolesTable({ rows }: { rows: StaffRoleOut[] }) {
  const urlState = useTableUrlState({
    defaultSort: { column: "name", direction: "asc" },
    defaultPageSize: 25,
  });
  const pageRows = useMemo(() => {
    const sorted = [...rows].sort((a, b) =>
      urlState.sortColumn === "holders" ? a.holders - b.holders : a.name.localeCompare(b.name),
    );
    if (urlState.sortDirection === "desc") sorted.reverse();
    const start = (urlState.page - 1) * urlState.pageSize;
    return sorted.slice(start, start + urlState.pageSize);
  }, [rows, urlState.sortColumn, urlState.sortDirection, urlState.page, urlState.pageSize]);

  return (
    <DataTable<StaffRoleOut>
      id="staff-roles"
      columns={columns}
      data={pageRows}
      urlState={urlState}
      state={{ totalRows: rows.length, isError: false, isPermissionDenied: false }}
      emptyState={{
        title: "No roles yet",
        description: "Create a role, then give it to your staff.",
      }}
    />
  );
}
