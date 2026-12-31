"use client";

import { useMemo } from "react";
import {
  DataTable,
  type DataTableProps,
  FormattedDate,
  Money,
  StatusBadge,
  useTableUrlState,
} from "@sacco/ui";

export interface MemberFeeRow {
  id: string;
  fee_name: string;
  /** Set for a penalty on one of the member's loans. */
  loan_reference: string | null;
  amount: string;
  owed: string;
  status: string;
  waived_amount?: string | null;
  waived_at?: string | null;
  assessed_at?: string;
  period_start?: string;
}

const columns: DataTableProps<MemberFeeRow>["columns"] = [
  {
    id: "fee_name",
    accessorKey: "fee_name",
    header: "Fee",
    cell: ({ row }) => (
      <div className="flex flex-col gap-1 py-2">
        <span className="font-medium">{row.original.fee_name}</span>
        {row.original.loan_reference ? (
          <span className="text-[13px] text-[var(--text-secondary)]">
            Loan {row.original.loan_reference}
          </span>
        ) : null}
      </div>
    ),
  },
  {
    id: "amount",
    accessorKey: "amount",
    header: "Amount",
    cell: ({ row }) => <Money amount={row.original.amount} />,
  },
  {
    id: "owed",
    accessorKey: "owed",
    header: "Still owed",
    cell: ({ row }) => <Money amount={row.original.owed} />,
  },
  {
    id: "status",
    accessorKey: "status",
    header: "Status",
    cell: ({ row }) => (
      <div className="flex flex-col items-start gap-1 py-2">
        <StatusBadge entity="fee_assessment" status={row.original.status} />
        {row.original.waived_amount ? (
          <span className="text-[13px] text-[var(--text-secondary)]">
            <Money amount={row.original.waived_amount} /> waived
            {row.original.waived_at ? (
              <>
                {" on "}
                <FormattedDate value={row.original.waived_at} />
              </>
            ) : null}
          </span>
        ) : null}
      </div>
    ),
  },
  {
    id: "period_start",
    accessorKey: "period_start",
    header: "Period",
    cell: ({ row }) =>
      row.original.period_start ? (
        <FormattedDate value={row.original.period_start} />
      ) : (
        "—"
      ),
  },
  {
    id: "assessed_at",
    accessorKey: "assessed_at",
    header: "Assessed on",
    cell: ({ row }) =>
      row.original.assessed_at ? (
        <FormattedDate value={row.original.assessed_at} />
      ) : (
        "—"
      ),
  },
];

export function MemberFeesTable({ rows }: { rows: MemberFeeRow[] }) {
  const urlState = useTableUrlState({ defaultPageSize: 25 });
  const pageRows = useMemo(() => {
    const start = (urlState.page - 1) * urlState.pageSize;
    return rows.slice(start, start + urlState.pageSize);
  }, [rows, urlState.page, urlState.pageSize]);

  return (
    <DataTable<MemberFeeRow>
      id="member-fees"
      columns={columns}
      data={pageRows}
      urlState={urlState}
      state={{
        totalRows: rows.length,
        isError: false,
        isPermissionDenied: false,
      }}
      emptyState={{
        title: "No fees",
        description: "Your fee assessments will appear here.",
      }}
    />
  );
}
