// admin/apps/portal/app/(tenant-authed)/savings/accounts/[id]/_components/AccountActions.tsx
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
  MoneyInput,
  Textarea,
  toast,
} from "@sacco/ui";
import { useTypedMutation } from "@sacco/api-client";
import {
  depositSchema,
  withdrawSchema,
  type DepositInput,
  type WithdrawInput,
} from "@sacco/schemas";
import { StaffGuard } from "@/auth/PermissionGuard";
import { useAuth } from "@/auth/use-auth";
import { GlAccountSelect } from "@/components/GlAccountSelect";
import { onlyAccountFor, type GlAccountOption } from "@/lib/gl-accounts";
import { toastPostError, useIdempotencyKey } from "@/lib/idempotency";

export function AccountActions({
  accountId,
  glAccounts,
}: {
  accountId: string;
  glAccounts: GlAccountOption[];
}) {
  const router = useRouter();
  const { resources } = useAuth();
  const cashAccountId = onlyAccountFor(glAccounts, "cash_payment")?.id ?? "";

  const [depositOpen, setDepositOpen] = useState(false);
  const [withdrawOpen, setWithdrawOpen] = useState(false);
  const [withdrawConfirm, setWithdrawConfirm] = useState(false);
  const [pendingWithdraw, setPendingWithdraw] = useState<WithdrawInput | null>(null);

  const [depositKey, renewDepositKey] = useIdempotencyKey();
  const [withdrawKey, renewWithdrawKey] = useIdempotencyKey();

  const depositForm = useForm<DepositInput>({
    resolver: zodResolver(depositSchema),
    defaultValues: { amount: "", payment_account_id: cashAccountId, idempotency_key: depositKey, narration: "" },
  });
  const withdrawForm = useForm<WithdrawInput>({
    resolver: zodResolver(withdrawSchema),
    defaultValues: { amount: "", payment_account_id: cashAccountId, idempotency_key: withdrawKey, narration: "" },
  });

  // The transaction is settled: close the form and give the next one a new key.
  const finishDeposit = () => {
    setDepositOpen(false);
    depositForm.reset({ amount: "", payment_account_id: cashAccountId, idempotency_key: renewDepositKey(), narration: "" });
    router.refresh();
  };
  const finishWithdraw = () => {
    setWithdrawConfirm(false);
    setWithdrawOpen(false);
    setPendingWithdraw(null);
    withdrawForm.reset({ amount: "", payment_account_id: cashAccountId, idempotency_key: renewWithdrawKey(), narration: "" });
    router.refresh();
  };

  const depositMutation = useTypedMutation<unknown, DepositInput>(
    async (vars) => {
      const res = await (
        resources.savings.deposit(accountId, vars as Record<string, unknown>) as Promise<{
          data?: unknown;
          error?: unknown;
        }>
      );
      if (res.error) throw res.error;
      return res.data;
    },
    {
      onSuccess: () => {
        toast.success("Deposit posted");
        finishDeposit();
      },
      onError: (error) => {
        toastPostError(error, { title: "The deposit was not posted", onConflict: finishDeposit });
      },
    },
  );

  const withdrawMutation = useTypedMutation<unknown, WithdrawInput>(
    async (vars) => {
      const res = await (
        resources.savings.withdraw(accountId, vars as Record<string, unknown>) as Promise<{
          data?: unknown;
          error?: unknown;
        }>
      );
      if (res.error) throw res.error;
      return res.data;
    },
    {
      onSuccess: () => {
        toast.success("Withdrawal requested — pending approval");
        finishWithdraw();
      },
      onError: (error) => {
        toastPostError(error, { title: "The withdrawal was not requested", onConflict: finishWithdraw });
      },
    },
  );

  return (
    <div className="flex items-center gap-2">
      <StaffGuard anyOf={["savings.deposit"]}>
        <Button onClick={() => { depositForm.reset({ amount: "", payment_account_id: cashAccountId, idempotency_key: depositKey, narration: "" }); setDepositOpen(true); }}>
          Deposit
        </Button>
      </StaffGuard>
      <StaffGuard anyOf={["savings.withdraw_request"]}>
        <Button variant="secondary" onClick={() => { withdrawForm.reset({ amount: "", payment_account_id: cashAccountId, idempotency_key: withdrawKey, narration: "" }); setWithdrawOpen(true); }}>
          Withdraw
        </Button>
      </StaffGuard>

      {/* Deposit — direct (no maker-checker) */}
      {depositOpen ? (
        <FormDialog
          title="Deposit"
          description="Post a deposit to this savings account."
          onDismiss={() => setDepositOpen(false)}
          onSubmit={depositForm.handleSubmit((values) => depositMutation.mutate(values))}
          footer={
            <>
              <Button type="button" variant="ghost" onClick={() => setDepositOpen(false)}>Cancel</Button>
              <Button type="submit" disabled={depositMutation.isPending}>Post deposit</Button>
            </>
          }
        >
          <FormField control={depositForm.control} name="amount" label="Amount" required
            render={({ field, id, describedBy, invalid }) => (
              <MoneyInput id={id} aria-describedby={describedBy} aria-invalid={invalid}
                value={field.value ?? ""} onValueChange={field.onChange}
                onBlur={field.onBlur} name={field.name} ref={field.ref} />
            )} />
          <FormField control={depositForm.control} name="payment_account_id" label="Cash or bank account" required
            render={({ field, id, describedBy, invalid }) => (
          <GlAccountSelect id={id} accounts={glAccounts} use="cash_payment"
            value={field.value} onChange={field.onChange}
            describedBy={describedBy} invalid={invalid} />
        )} />
          <FormField control={depositForm.control} name="narration" label="Narration"
            render={({ field, id, describedBy, invalid }) => (
              <Textarea id={id} rows={2} aria-describedby={describedBy} aria-invalid={invalid} {...field} />
            )} />
        </FormDialog>
      ) : null}

      {/* Withdraw — maker-checker */}
      {withdrawOpen ? (
        <FormDialog
          title="Withdraw"
          description="This creates an approval request; the withdrawal posts once another operator approves it."
          onDismiss={() => setWithdrawOpen(false)}
          onSubmit={withdrawForm.handleSubmit((values) => {
            setPendingWithdraw(values);
            setWithdrawOpen(false);
            setWithdrawConfirm(true);
          })}
          footer={
            <>
              <Button type="button" variant="ghost" onClick={() => setWithdrawOpen(false)}>Cancel</Button>
              <Button type="submit">Request withdrawal</Button>
            </>
          }
        >
          <FormField control={withdrawForm.control} name="amount" label="Amount" required
            render={({ field, id, describedBy, invalid }) => (
              <MoneyInput id={id} aria-describedby={describedBy} aria-invalid={invalid}
                value={field.value ?? ""} onValueChange={field.onChange}
                onBlur={field.onBlur} name={field.name} ref={field.ref} />
            )} />
          <FormField control={withdrawForm.control} name="payment_account_id" label="Cash or bank account" required
            render={({ field, id, describedBy, invalid }) => (
          <GlAccountSelect id={id} accounts={glAccounts} use="cash_payment"
            value={field.value} onChange={field.onChange}
            describedBy={describedBy} invalid={invalid} />
        )} />
          <FormField control={withdrawForm.control} name="narration" label="Narration"
            render={({ field, id, describedBy, invalid }) => (
              <Textarea id={id} rows={2} aria-describedby={describedBy} aria-invalid={invalid} {...field} />
            )} />
        </FormDialog>
      ) : null}

      <MakerCheckerConfirmDialog
        open={withdrawConfirm}
        onOpenChange={(o) => { setWithdrawConfirm(o); if (!o) setPendingWithdraw(null); }}
        operationLabel="savings withdrawal"
        subjectLabel={pendingWithdraw?.amount ?? ""}
        busy={withdrawMutation.isPending}
        onConfirm={() => { if (pendingWithdraw) withdrawMutation.mutate(pendingWithdraw); }}
      />
    </div>
  );
}
