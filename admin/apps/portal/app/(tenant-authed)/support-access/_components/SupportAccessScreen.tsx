"use client";

import { useState } from "react";
import { useRouter } from "next/navigation";
import {
  Button,
  ConfirmDialog,
  DataTable,
  type DataTableProps,
  FormattedDateTime,
  toast,
  useTableUrlState,
} from "@sacco/ui";
import { queryKeys, useTypedMutation } from "@sacco/api-client";
import type {
  SaccoSupportAccessOut,
  SaccoSupportRequestOut,
  SaccoSupportSessionOut,
} from "@sacco/schemas";
import { useAuth } from "@/auth/use-auth";
import { apiErrorMessage } from "@/lib/api-error";

type Action = "approve" | "reject" | "end";
interface Pending {
  action: Action;
  id: string;
  name: string;
}

function Person({ name, email }: { name: string; email: string }) {
  return (
    <div className="flex flex-col">
      <span className="font-medium">{name}</span>
      <span className="text-[13px] text-[var(--text-secondary)]">{email}</span>
    </div>
  );
}

function pageOf<T>(rows: T[], page: number, size: number): T[] {
  return rows.slice((page - 1) * size, page * size);
}

/** The SACCO admin decides who from the platform may look in, and for how long. */
export function SupportAccessScreen({ data }: { data: SaccoSupportAccessOut }) {
  const router = useRouter();
  const { resources } = useAuth();
  const [pending, setPending] = useState<Pending | null>(null);
  const requestsState = useTableUrlState({ paramPrefix: "requests_", defaultPageSize: 25 });
  const sessionsState = useTableUrlState({ paramPrefix: "sessions_", defaultPageSize: 25 });

  const mutation = useTypedMutation<unknown, Pending>(
    async ({ action, id }) => {
      const res = await (resources.supportAccess[action](id) as Promise<{
        data?: unknown;
        error?: unknown;
      }>);
      if (res.error) throw res.error;
      return res.data;
    },
    {
      invalidates: [queryKeys.supportAccess.root()],
      onSuccess: (_data, { action }) => {
        toast.success(
          { approve: "Access allowed", reject: "Access refused", end: "Access ended" }[action],
        );
        setPending(null);
        router.refresh();
      },
      onError: (error) => {
        toast.error("That didn't work", {
          description: apiErrorMessage(error, "Please try again."),
        });
        setPending(null);
        // The request may have lapsed or been withdrawn in the meantime.
        router.refresh();
      },
    },
  );

  const requestColumns: DataTableProps<SaccoSupportRequestOut>["columns"] = [
    {
      id: "who",
      header: "Who",
      enableSorting: false,
      cell: ({ row }) => (
        <Person name={row.original.requested_by_name} email={row.original.requested_by_email} />
      ),
    },
    { id: "reason", accessorKey: "reason", header: "Why", enableSorting: false },
    {
      id: "requested_at",
      header: "Asked",
      enableSorting: false,
      cell: ({ row }) => <FormattedDateTime value={row.original.requested_at} />,
    },
    {
      id: "actions",
      header: "",
      enableSorting: false,
      cell: ({ row }) => {
        const ask = (action: Action) => () =>
          setPending({ action, id: row.original.id, name: row.original.requested_by_name });
        return (
          <div className="flex justify-end gap-2">
            <Button size="sm" onClick={ask("approve")}>
              Allow
            </Button>
            <Button size="sm" variant="secondary" onClick={ask("reject")}>
              Refuse
            </Button>
          </div>
        );
      },
    },
  ];

  const sessionColumns: DataTableProps<SaccoSupportSessionOut>["columns"] = [
    {
      id: "who",
      header: "Who",
      enableSorting: false,
      cell: ({ row }) => (
        <Person name={row.original.visitor_name} email={row.original.visitor_email} />
      ),
    },
    { id: "reason", accessorKey: "reason", header: "Why", enableSorting: false },
    {
      id: "expires_at",
      header: "Ends",
      enableSorting: false,
      cell: ({ row }) => <FormattedDateTime value={row.original.expires_at} />,
    },
    {
      id: "actions",
      header: "",
      enableSorting: false,
      cell: ({ row }) => (
        <div className="flex justify-end">
          <Button
            size="sm"
            variant="destructive"
            onClick={() =>
              setPending({ action: "end", id: row.original.id, name: row.original.visitor_name })
            }
          >
            End now
          </Button>
        </div>
      ),
    },
  ];

  const name = pending?.name ?? "";
  const copy = {
    approve: {
      title: `Let ${name} look in?`,
      description: `They can see your SACCO's records, including members, for ${data.access_minutes} minutes. They can't change anything, and you can end it at any time.`,
      confirmLabel: "Allow access",
    },
    reject: {
      title: `Refuse ${name}?`,
      description: "They get no access. They can ask again.",
      confirmLabel: "Refuse access",
    },
    end: {
      title: `End ${name}'s access?`,
      description: "They are signed out straight away.",
      confirmLabel: "End access",
    },
  }[pending?.action ?? "approve"];

  return (
    <div className="flex flex-col gap-6">
      <div className="flex flex-col gap-1">
        <h1 className="text-[var(--text-h3)] font-semibold">Support access</h1>
        <p className="max-w-2xl text-[var(--text-secondary)]">
          The platform&apos;s support team can only look at your SACCO&apos;s records when you
          allow it. Access is view only and ends after {data.access_minutes} minutes.
        </p>
      </div>

      <section className="flex flex-col gap-3">
        <h2 className="text-[var(--text-h5)] font-semibold">Waiting for your decision</h2>
        <DataTable<SaccoSupportRequestOut>
          id="support-requests"
          columns={requestColumns}
          data={pageOf(data.requests, requestsState.page, requestsState.pageSize)}
          urlState={requestsState}
          state={{ totalRows: data.requests.length, isError: false, isPermissionDenied: false }}
          emptyState={{
            title: "No requests",
            description: "You'll be notified when someone asks for access.",
          }}
        />
      </section>

      <section className="flex flex-col gap-3">
        <h2 className="text-[var(--text-h5)] font-semibold">Looking in now</h2>
        <DataTable<SaccoSupportSessionOut>
          id="support-sessions"
          columns={sessionColumns}
          data={pageOf(data.sessions, sessionsState.page, sessionsState.pageSize)}
          urlState={sessionsState}
          state={{ totalRows: data.sessions.length, isError: false, isPermissionDenied: false }}
          emptyState={{
            title: "Nobody has access",
            description: "Access you allow shows here until it ends.",
          }}
        />
      </section>

      <ConfirmDialog
        open={pending !== null}
        onOpenChange={(open) => {
          if (!open) setPending(null);
        }}
        title={copy.title}
        description={copy.description}
        confirmLabel={copy.confirmLabel}
        destructive={pending?.action !== "approve"}
        busy={mutation.isPending}
        onConfirm={() => {
          if (pending) mutation.mutate(pending);
        }}
      />
    </div>
  );
}
