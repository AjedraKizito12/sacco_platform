// admin/apps/portal/app/(tenant-authed)/fees/assessments/[id]/_components/RecordCollectionButton.tsx
"use client";

import { useState } from "react";
import { useRouter } from "next/navigation";
import { useForm } from "react-hook-form";
import { zodResolver } from "@hookform/resolvers/zod";
import {
  Button,
  FormDialog,
  FormField,
  MoneyInput,
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
  toast,
} from "@sacco/ui";
import { useTypedMutation } from "@sacco/api-client";
import {
  feeCollectionSchema,
  type FeeCollectionInput,
  type FeeCollectionOut,
  type AccountUse,
} from "@sacco/schemas";
import { useAuth } from "@/auth/use-auth";
import { GlAccountSelect } from "@/components/GlAccountSelect";
import { onlyAccountFor, type GlAccountOption } from "@/lib/gl-accounts";
import { toastPostError, useIdempotencyKey } from "@/lib/idempotency";

const TERMINAL = new Set(["paid", "waived", "cancelled"]);

const contraUse = (method: string): AccountUse =>
  method === "cash" ? "cash_payment" : "fee_journal_voucher";

export function RecordCollectionButton({
  assessmentId,
  status,
  glAccounts,
}: {
  assessmentId: string;
  status: string;
  glAccounts: GlAccountOption[];
}) {
  const router = useRouter();
  const { resources } = useAuth();
  const contraDefault = (method: string) => onlyAccountFor(glAccounts, contraUse(method))?.id ?? "";
  const [open, setOpen] = useState(false);
  const [idemKey, renewKey] = useIdempotencyKey();

  const form = useForm<FeeCollectionInput>({
    resolver: zodResolver(feeCollectionSchema),
    defaultValues: {
      fee_assessment_id: assessmentId,
      amount: "",
      method: "cash",
      contra_account_id: contraDefault("cash"),
      idempotency_key: idemKey,
    },
  });

  // The transaction is settled: close the form and give the next one a new key.
  const finish = () => {
    setOpen(false);
    form.reset({
      fee_assessment_id: assessmentId,
      amount: "",
      method: "cash",
      contra_account_id: contraDefault("cash"),
      idempotency_key: renewKey(),
    });
    router.refresh();
  };

  const mutation = useTypedMutation<FeeCollectionOut, FeeCollectionInput>(
    async (vars) => {
      const res = await (
        resources.fees.recordCollection(vars) as Promise<{
          data?: FeeCollectionOut;
          error?: unknown;
        }>
      );
      if (res.error) throw res.error;
      return res.data as FeeCollectionOut;
    },
    {
      onSuccess: () => {
        toast.success("Collection recorded");
        finish();
      },
      onError: (error) => {
        toastPostError(error, { title: "The collection was not recorded", onConflict: finish });
      },
    },
  );

  if (TERMINAL.has(status)) return null;

  return (
    <>
      <Button onClick={() => setOpen(true)}>Record collection</Button>
      {open ? (
        <FormDialog
          title="Record collection"
          description="Record a payment against this assessment."
          onDismiss={() => setOpen(false)}
          onSubmit={form.handleSubmit((values) => mutation.mutate(values))}
          footer={
            <>
              <Button type="button" variant="ghost" onClick={() => setOpen(false)}>Cancel</Button>
              <Button type="submit" disabled={mutation.isPending}>Record</Button>
            </>
          }
        >
          <FormField control={form.control} name="amount" label="Amount" required
            render={({ field, id, describedBy, invalid }) => (
              <MoneyInput id={id} aria-describedby={describedBy} aria-invalid={invalid}
                value={field.value ?? ""} onValueChange={field.onChange}
                onBlur={field.onBlur} name={field.name} ref={field.ref} />
            )} />
          <FormField control={form.control} name="method" label="Method" required
            render={({ field, id, describedBy, invalid }) => (
              <Select value={field.value} onValueChange={(method) => {
                field.onChange(method);
                // The other method's accounts don't apply any more.
                form.setValue("contra_account_id", contraDefault(method));
              }}>
                <SelectTrigger id={id} aria-describedby={describedBy} aria-invalid={invalid}>
                  <SelectValue placeholder="Choose…" />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value="cash">Cash</SelectItem>
                  <SelectItem value="journal_voucher">Journal voucher</SelectItem>
                </SelectContent>
              </Select>
            )} />
          <FormField control={form.control} name="contra_account_id" label="Ledger account" required
            render={({ field, id, describedBy, invalid }) => (
              <GlAccountSelect id={id} accounts={glAccounts} use={contraUse(form.watch("method"))}
                value={field.value} onChange={field.onChange}
                describedBy={describedBy} invalid={invalid} />
            )} />
        </FormDialog>
      ) : null}
    </>
  );
}
