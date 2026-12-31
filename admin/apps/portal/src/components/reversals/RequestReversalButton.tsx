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
  Money,
  Textarea,
  toast,
} from "@sacco/ui";
import { useTypedMutation } from "@sacco/api-client";
import { reversalSchema, type ReversalInput, type ReversalKind } from "@sacco/schemas";
import { StaffGuard } from "@/auth/PermissionGuard";
import { useAuth } from "@/auth/use-auth";
import { toastPostError, useIdempotencyKey } from "@/lib/idempotency";

const WHAT: Record<ReversalKind, { name: string; effect: string }> = {
  savings_transaction: {
    name: "savings transaction",
    effect: "The money goes back the way it came and the balance changes.",
  },
  share_transaction: {
    name: "share purchase",
    effect: "The shares are taken off and the money goes back at the price paid.",
  },
  fee_collection: {
    name: "fee payment",
    effect: "The fee is owed again. It won't be taken from savings on its own.",
  },
  loan_repayment: {
    name: "loan repayment",
    effect:
      "The loan owes this money again. Its schedule, its status and what its guarantors " +
      "have on hold go back to what they were.",
  },
};

export function RequestReversalButton({
  kind,
  row,
}: {
  kind: ReversalKind;
  row: { id: string; amount: string };
}) {
  const router = useRouter();
  const { resources } = useAuth();
  const { name, effect } = WHAT[kind];
  const [step, setStep] = useState<"closed" | "reason" | "confirm">("closed");
  const [key, renewKey] = useIdempotencyKey();
  const form = useForm<ReversalInput>({
    resolver: zodResolver(reversalSchema),
    defaultValues: { reason: "" },
  });

  const finish = () => {
    setStep("closed");
    form.reset({ reason: "" });
    renewKey();
    router.refresh();
  };

  const mutation = useTypedMutation<unknown, ReversalInput>(
    async ({ reason }) => {
      const res = await (resources.reversals.request({
        kind,
        transaction_id: row.id,
        reason,
        idempotency_key: key,
      }) as Promise<{ data?: unknown; error?: unknown }>);
      if (res.error) throw res.error;
      return res.data;
    },
    {
      onSuccess: () => {
        toast.success("Reversal requested — pending approval");
        finish();
      },
      onError: (error) => {
        toastPostError(error, { title: "The reversal was not requested", onConflict: finish });
      },
    },
  );

  return (
    <StaffGuard anyOf={["reversals.request"]}>
      <Button size="sm" variant="ghost" onClick={() => setStep("reason")}>
        Request reversal
      </Button>

      {step === "reason" ? (
        <FormDialog
          title={`Reverse this ${name}`}
          description="This creates an approval request; nothing changes until another person approves it."
          onDismiss={() => setStep("closed")}
          onSubmit={form.handleSubmit(() => setStep("confirm"))}
          footer={
            <>
              <Button type="button" variant="ghost" onClick={() => setStep("closed")}>
                Cancel
              </Button>
              <Button type="submit">Request reversal</Button>
            </>
          }
        >
          <p className="text-[var(--text-secondary)]">
            <Money amount={row.amount} /> is taken back by a new, opposite entry. {effect} The
            original entry stays on record.
          </p>
          <FormField
            control={form.control}
            name="reason"
            label="Reason"
            required
            render={({ field, id, describedBy, invalid }) => (
              <Textarea
                id={id}
                rows={3}
                aria-describedby={describedBy}
                aria-invalid={invalid}
                {...field}
              />
            )}
          />
        </FormDialog>
      ) : null}

      <MakerCheckerConfirmDialog
        open={step === "confirm"}
        onOpenChange={(open) => {
          if (!open) setStep("closed");
        }}
        operationLabel="reversal"
        subjectLabel={`${name} of ${row.amount}`}
        busy={mutation.isPending}
        onConfirm={() => mutation.mutate(form.getValues())}
      />
    </StaffGuard>
  );
}
