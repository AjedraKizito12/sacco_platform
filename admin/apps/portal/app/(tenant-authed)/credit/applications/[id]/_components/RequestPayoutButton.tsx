// admin/apps/portal/app/(tenant-authed)/credit/applications/[id]/_components/RequestPayoutButton.tsx
"use client";

import { useState } from "react";
import { useRouter } from "next/navigation";
import { useForm } from "react-hook-form";
import { zodResolver } from "@hookform/resolvers/zod";
import {
  Button,
  FormDialog,
  FormField,
  MakerCheckerConfirmDialog,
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
} from "@sacco/schemas";
import { useAuth } from "@/auth/use-auth";
import { toastPostError, useIdempotencyKey } from "@/lib/idempotency";
import { BlockedReason } from "@/components/BlockedReason";

/** Payout-account choice, shown only when the application carries no account
 * (member-submitted applications never do). The server page builds the options:
 * the borrower's savings accounts for member_savings, GL accounts otherwise. */
export interface DisbursementAccountChoice {
  label: string;
  options: { id: string; label: string }[];
}

type PayoutBody = { idempotency_key: string; disbursement_account_id?: string };

/** Asks for an approved loan to be paid out. Somebody else approves the payout. */
export function RequestPayoutButton({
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
  const [pending, setPending] = useState<PayoutBody | null>(null);
  const [idemKey, renewKey] = useIdempotencyKey();

  const form = useForm<DisburseWithAccountInput>({
    resolver: zodResolver(disburseWithAccountSchema),
    defaultValues: {
      idempotency_key: idemKey,
      disbursement_account_id:
        accountChoice?.options.length === 1 ? accountChoice.options[0]!.id : "",
    },
  });

  const finish = () => {
    setOpen(false);
    setPending(null);
    form.setValue("idempotency_key", renewKey());
    router.refresh();
  };

  const mutation = useTypedMutation<unknown, PayoutBody>(
    async (body) => {
      const res = await (
        resources.credit.disburse(applicationId, body) as Promise<{
          data?: unknown;
          error?: unknown;
        }>
      );
      if (res.error) throw res.error;
      return res.data;
    },
    {
      onSuccess: () => {
        toast.success("Payout requested — pending approval");
        finish();
      },
      onError: (error) => {
        toastPostError(error, { title: "The payout was not requested", onConflict: finish });
      },
    },
  );

  if (blockedReason) {
    return (
      <div className="flex flex-col items-end gap-2">
        <Button disabled aria-describedby="payout-blocked">Request payout</Button>
        <BlockedReason id="payout-blocked">{blockedReason}</BlockedReason>
      </div>
    );
  }

  const confirm = (
    <MakerCheckerConfirmDialog
      open={pending !== null}
      onOpenChange={(o) => { if (!o) setPending(null); }}
      operationLabel="loan payout"
      subjectLabel="this approved loan"
      busy={mutation.isPending}
      onConfirm={() => { if (pending) mutation.mutate(pending); }}
    />
  );

  if (!accountChoice) {
    return (
      <>
        <Button onClick={() => setPending({ idempotency_key: idemKey })}>Request payout</Button>
        {confirm}
      </>
    );
  }

  return (
    <>
      <Button onClick={() => setOpen(true)}>Request payout</Button>
      {open ? (
        <FormDialog
          title="Request loan payout"
          description="This application has no payout account yet. Choose where the loan is paid."
          onDismiss={() => setOpen(false)}
          onSubmit={form.handleSubmit((values) => {
            setOpen(false);
            setPending(values);
          })}
          footer={
            <>
              <Button type="button" variant="ghost" onClick={() => setOpen(false)}>
                Cancel
              </Button>
              <Button type="submit">Continue</Button>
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
      {confirm}
    </>
  );
}
