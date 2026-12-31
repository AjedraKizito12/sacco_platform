// admin/apps/portal/app/(tenant-authed)/credit/applications/[id]/_components/DisburseButton.tsx
"use client";

import { useState } from "react";
import { useRouter } from "next/navigation";
import { useForm } from "react-hook-form";
import { zodResolver } from "@hookform/resolvers/zod";
import {
  Button,
  ConfirmDialog,
  FormDialog,
  FormField,
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
  toast,
} from "@sacco/ui";
import { useTypedMutation } from "@sacco/api-client";
import {
  disburseWithAccountSchema,
  type DisburseWithAccountInput,
  type LoanOut,
} from "@sacco/schemas";
import { useAuth } from "@/auth/use-auth";
import { apiErrorMessage } from "@/lib/api-error";
import { BlockedReason } from "@/components/BlockedReason";

/** Payout-account choice, shown only when the application carries no account
 * (member-submitted applications never do). The server page builds the options:
 * the borrower's savings accounts for member_savings, GL accounts otherwise. */
export interface DisbursementAccountChoice {
  label: string;
  options: { id: string; label: string }[];
}

type DisburseBody = { idempotency_key: string; disbursement_account_id?: string };

export function DisburseButton({
  applicationId,
  accountChoice,
  blockedReason,
}: {
  applicationId: string;
  accountChoice?: DisbursementAccountChoice;
  /** Why the API would refuse the payout now. */
  blockedReason?: string;
}) {
  const router = useRouter();
  const { resources } = useAuth();
  const [open, setOpen] = useState(false);
  const [idemKey] = useState(() => crypto.randomUUID());

  const form = useForm<DisburseWithAccountInput>({
    resolver: zodResolver(disburseWithAccountSchema),
    defaultValues: {
      idempotency_key: idemKey,
      disbursement_account_id:
        accountChoice?.options.length === 1 ? accountChoice.options[0]!.id : "",
    },
  });

  const mutation = useTypedMutation<LoanOut, DisburseBody>(
    async (body) => {
      const res = await (
        resources.credit.disburse(applicationId, body) as Promise<{
          data?: LoanOut;
          error?: unknown;
        }>
      );
      if (res.error) throw res.error;
      return res.data as LoanOut;
    },
    {
      onSuccess: (data) => {
        toast.success("Loan disbursed");
        setOpen(false);
        router.push(`/credit/loans/${data.id}`);
      },
      onError: (error) => {
        toast.error("The loan was not disbursed", {
          description: apiErrorMessage(error, "Please try again."),
        });
      },
    },
  );

  if (blockedReason) {
    return (
      <div className="flex flex-col items-end gap-2">
        <Button disabled aria-describedby="disburse-blocked">Disburse</Button>
        <BlockedReason id="disburse-blocked">{blockedReason}</BlockedReason>
      </div>
    );
  }

  if (!accountChoice) {
    return (
      <>
        <Button onClick={() => setOpen(true)}>Disburse</Button>
        <ConfirmDialog
          open={open}
          onOpenChange={setOpen}
          title="Disburse loan"
          description="This creates the loan and posts the disbursement. This cannot be undone."
          confirmLabel="Disburse"
          busy={mutation.isPending}
          onConfirm={() => mutation.mutate({ idempotency_key: idemKey })}
        />
      </>
    );
  }

  return (
    <>
      <Button onClick={() => setOpen(true)}>Disburse</Button>
      {open ? (
        <FormDialog
          title="Disburse loan"
          description="This application has no payout account yet. Choose where the loan is paid, then disburse. This cannot be undone."
          onDismiss={() => setOpen(false)}
          onSubmit={form.handleSubmit((values) => mutation.mutate(values))}
          footer={
            <>
              <Button type="button" variant="ghost" onClick={() => setOpen(false)}>
                Cancel
              </Button>
              <Button type="submit" disabled={mutation.isPending}>
                Disburse loan
              </Button>
            </>
          }
        >
          <FormField
            control={form.control}
            name="disbursement_account_id"
            label={accountChoice.label}
            required
            {...(accountChoice.options.length === 0
              ? { helpText: "No eligible accounts found for this application." }
              : {})}
            render={({ field, id, describedBy, invalid }) => (
              <Select value={field.value} onValueChange={field.onChange}>
                <SelectTrigger id={id} aria-describedby={describedBy} aria-invalid={invalid}>
                  <SelectValue placeholder="Choose an account…" />
                </SelectTrigger>
                <SelectContent>
                  {accountChoice.options.map((o) => (
                    <SelectItem key={o.id} value={o.id}>
                      {o.label}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            )}
          />
        </FormDialog>
      ) : null}
    </>
  );
}
