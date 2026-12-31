"use client";

import Link from "next/link";
import { type DataTableProps, FormattedDate, StatusBadge } from "@sacco/ui";
import type { ReversalFields, ReversalKind } from "@sacco/schemas";
import { StaffGuard } from "@/auth/PermissionGuard";
import { RequestReversalButton } from "./RequestReversalButton";

export type ReversibleRow = ReversalFields & {
  id: string;
  amount: string;
  journal_entry_id?: string;
  posted_at?: string;
  created_at?: string;
  collected_at?: string;
};

const recordedAt = (row: ReversibleRow) => row.posted_at ?? row.created_at ?? row.collected_at;

/**
 * The last column of every payment list: whether a payment was reversed, by which
 * other payment, and the button to ask for it. Members get no `kind`, and so no button.
 */
export function reversalColumn<T extends ReversibleRow>(
  rows: T[],
  kind?: ReversalKind,
): DataTableProps<T>["columns"][number] {
  return {
    id: "reversal",
    header: "Reversal",
    enableSorting: false,
    cell: ({ row }) => <ReversalCell row={row.original} rows={rows} kind={kind} />,
  };
}

function ReversalCell({
  row,
  rows,
  kind,
}: {
  row: ReversibleRow;
  rows: ReversibleRow[];
  kind: ReversalKind | undefined;
}) {
  const note = row.reversal;
  if (!note) {
    return kind && row.can_reverse ? <RequestReversalButton kind={kind} row={row} /> : null;
  }

  const other = rows.find((r) => r.id === note.other_id);
  const otherDate = other ? recordedAt(other) : undefined;
  return (
    <div className="flex flex-col items-start gap-1 py-2">
      <StatusBadge entity="reversal" status={note.status} />
      {note.status !== "pending" && otherDate ? (
        <span className="text-[13px] text-[var(--text-secondary)]">
          {note.status === "reversed" ? "By the entry of " : "Of the entry of "}
          <FormattedDate value={otherDate} />
        </span>
      ) : null}
      {note.reason ? (
        <span className="text-[13px] text-[var(--text-secondary)]">{note.reason}</span>
      ) : null}
      {kind && note.approval_request_id ? (
        <Link
          href={`/approvals/${note.approval_request_id}`}
          className="text-[13px] text-[var(--text-link)]"
        >
          View request
        </Link>
      ) : null}
      {kind && other?.journal_entry_id ? (
        <StaffGuard anyOf={["ledger.view"]}>
          <Link
            href={`/ledger/journal-entries/${other.journal_entry_id}`}
            className="text-[13px] text-[var(--text-link)]"
          >
            {note.status === "reversed" ? "View reversal" : "View original"}
          </Link>
        </StaffGuard>
      ) : null}
    </div>
  );
}
