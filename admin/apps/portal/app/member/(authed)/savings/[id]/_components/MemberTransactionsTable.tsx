"use client";

import { useMemo } from "react";
import {
  DataTable,
  type DataTableProps,
  FormattedDateTime,
  Money,
  useTableUrlState,
} from "@sacco/ui";
import type { ReversalFields } from "@sacco/schemas";
import { reversalColumn } from "@/components/reversals/reversal-column";
import { transactionLabel } from "@/lib/transaction-labels";

export interface MemberTransactionRow extends ReversalFields {
  id: string;
  transaction_type: string;
  posted_at: string;
  amount: string;
  narration: string | null;
}

const columns: DataTableProps<MemberTransactionRow>["columns"] = [
  {
    id: "posted_at",
    accessorKey: "posted_at",
    header: "Date",
    cell: ({ row }) => <FormattedDateTime value={row.original.posted_at} />,
  },
  {
    id: "transaction_type",
    accessorKey: "transaction_type",
    header: "Type",
    cell: ({ row }) => transactionLabel(row.original.transaction_type),
  },
  {
    id: "amount",
    accessorKey: "amount",
    header: "Amount",
    cell: ({ row }) => <Money amount={row.original.amount} />,
  },
  {
    id: "narration",
    accessorKey: "narration",
    header: "Narration",
    cell: ({ row }) => row.original.narration ?? "—",
  },
];

export function MemberTransactionsTable({
  rows,
}: {
  rows: MemberTransactionRow[];
}) {
  const urlState = useTableUrlState({ defaultPageSize: 25 });
  const pageRows = useMemo(() => {
    const start = (urlState.page - 1) * urlState.pageSize;
    return rows.slice(start, start + urlState.pageSize);
  }, [rows, urlState.page, urlState.pageSize]);

  const withReversals = useMemo(() => [...columns, reversalColumn(rows)], [rows]);

  return (
    <DataTable<MemberTransactionRow>
      id="member-savings-transactions"
      columns={withReversals}
      data={pageRows}
      urlState={urlState}
      state={{
        totalRows: rows.length,
        isError: false,
        isPermissionDenied: false,
      }}
      emptyState={{
        title: "No transactions yet",
        description: "Deposits and withdrawals appear here.",
      }}
    />
  );
}
