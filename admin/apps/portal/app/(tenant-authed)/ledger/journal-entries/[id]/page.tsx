// admin/apps/portal/app/(tenant-authed)/ledger/journal-entries/[id]/page.tsx
import type { ReactNode } from "react";
import Link from "next/link";
import { notFound } from "next/navigation";
import { Card, FormattedDateTime, StatusBadge } from "@sacco/ui";
import type { JournalEntryOut } from "@sacco/schemas";
import { getTenantPageContext } from "@/auth/server-page-context";
import { LinesTable } from "./_components/LinesTable";

export const metadata = { title: "Journal entry" };

function Row({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="flex justify-between gap-4">
      <span className="text-[var(--text-secondary)]">{label}</span>
      <span className="text-right">{children}</span>
    </div>
  );
}

function EntryLink({ id }: { id: string }) {
  return (
    <Link href={`/ledger/journal-entries/${id}`} className="text-[var(--text-link)]">
      View entry
    </Link>
  );
}

export default async function JournalEntryDetailPage({
  params,
}: {
  params: Promise<{ id: string }>;
}) {
  const { id } = await params;
  const { resources } = await getTenantPageContext("ledger.view");
  const { data: entry } = await (resources.ledger.getJournalEntry(id) as Promise<{
    data?: JournalEntryOut;
    error?: unknown;
  }>);
  if (!entry) notFound();

  return (
    <div className="flex flex-col gap-6">
      <div className="flex items-center gap-3">
        <h1 className="text-[var(--text-h3)] font-semibold">{entry.reference}</h1>
        {entry.reversed_by_id ? <StatusBadge entity="reversal" status="reversed" /> : null}
        {entry.reversal_of_id ? <StatusBadge entity="reversal" status="reversal" /> : null}
      </div>

      <Card className="flex flex-col gap-3 p-6">
        <Row label="Description">{entry.description}</Row>
        <Row label="Posted">
          <FormattedDateTime value={entry.posted_at} />
        </Row>
        {entry.reversed_by_id ? (
          <Row label="Reversed by">
            <EntryLink id={entry.reversed_by_id} />
          </Row>
        ) : null}
        {entry.reversal_of_id ? (
          <>
            <Row label="Reverses">
              <EntryLink id={entry.reversal_of_id} />
            </Row>
            <Row label="Reason">{entry.reversal_reason}</Row>
          </>
        ) : null}
      </Card>

      <h2 className="text-[var(--text-h5)] font-semibold">Lines</h2>
      <LinesTable rows={entry.lines} />
    </div>
  );
}
