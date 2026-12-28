// admin/apps/portal/app/(tenant-authed)/shares/accounts/[id]/_components/AccountActions.tsx
"use client";

import { useState } from "react";
import { useRouter } from "next/navigation";
import { useForm } from "react-hook-form";
import { zodResolver } from "@hookform/resolvers/zod";
import {
  Button,
  FormDialog,
  FormField,
  Input,
  MakerCheckerConfirmDialog,
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
  Textarea,
  toast,
} from "@sacco/ui";
import { useTypedMutation } from "@sacco/api-client";
import {
  purchaseSharesSchema,
  redeemSharesSchema,
  type PurchaseSharesInput,
  type RedeemSharesInput,
} from "@sacco/schemas";
import { useAuth } from "@/auth/use-auth";
import { toastPostError, useIdempotencyKey } from "@/lib/idempotency";

export interface GlAccountOption {
  id: string;
  code: string;
  name: string;
  account_type: string;
}

export function AccountActions({
  accountId,
  glAccounts,
}: {
  accountId: string;
  glAccounts: GlAccountOption[];
}) {
  const router = useRouter();
  const { resources } = useAuth();

  const [purchaseOpen, setPurchaseOpen] = useState(false);
  const [redeemOpen, setRedeemOpen] = useState(false);
  const [redeemConfirm, setRedeemConfirm] = useState(false);
  const [pendingRedeem, setPendingRedeem] = useState<RedeemSharesInput | null>(null);

  const [purchaseKey, renewPurchaseKey] = useIdempotencyKey();
  const [redeemKey, renewRedeemKey] = useIdempotencyKey();

  const purchaseForm = useForm<PurchaseSharesInput>({
    resolver: zodResolver(purchaseSharesSchema),
    defaultValues: { quantity: "", payment_account_id: "", idempotency_key: purchaseKey },
  });
  const redeemForm = useForm<RedeemSharesInput>({
    resolver: zodResolver(redeemSharesSchema),
    defaultValues: { quantity: "", payment_account_id: "", reason: "", idempotency_key: redeemKey },
  });

  // The transaction is settled: close the form and give the next one a new key.
  const finishPurchase = () => {
    setPurchaseOpen(false);
    purchaseForm.reset({ quantity: "", payment_account_id: "", idempotency_key: renewPurchaseKey() });
    router.refresh();
  };
  const finishRedeem = () => {
    setRedeemConfirm(false);
    setRedeemOpen(false);
    setPendingRedeem(null);
    redeemForm.reset({ quantity: "", payment_account_id: "", reason: "", idempotency_key: renewRedeemKey() });
    router.refresh();
  };

  const purchaseMutation = useTypedMutation<unknown, PurchaseSharesInput>(
    async (vars) => {
      const res = await (
        resources.shares.purchase(accountId, vars as Record<string, unknown>) as Promise<{
          data?: unknown;
          error?: unknown;
        }>
      );
      if (res.error) throw res.error;
      return res.data;
    },
    {
      onSuccess: () => {
        toast.success("Shares purchased");
        finishPurchase();
      },
      onError: (error) => {
        toastPostError(error, { title: "The purchase was not posted", onConflict: finishPurchase });
      },
    },
  );

  const redeemMutation = useTypedMutation<unknown, RedeemSharesInput>(
    async (vars) => {
      const res = await (
        resources.shares.redeem(accountId, vars as Record<string, unknown>) as Promise<{
          data?: unknown;
          error?: unknown;
        }>
      );
      if (res.error) throw res.error;
      return res.data;
    },
    {
      onSuccess: () => {
        toast.success("Redemption requested — pending approval");
        finishRedeem();
      },
      onError: (error) => {
        toastPostError(error, { title: "The redemption was not requested", onConflict: finishRedeem });
      },
    },
  );

  const glSelect = (
    field: { value: string; onChange: (v: string) => void },
    id: string,
    describedBy: string | undefined,
    invalid: boolean,
  ) => (
    <Select value={field.value} onValueChange={field.onChange}>
      <SelectTrigger id={id} aria-describedby={describedBy} aria-invalid={invalid}>
        <SelectValue placeholder="Choose a GL account…" />
      </SelectTrigger>
      <SelectContent>
        {glAccounts.map((a) => (
          <SelectItem key={a.id} value={a.id}>{a.code} — {a.name}</SelectItem>
        ))}
      </SelectContent>
    </Select>
  );

  return (
    <div className="flex items-center gap-2">
      <Button onClick={() => { purchaseForm.reset({ quantity: "", payment_account_id: "", idempotency_key: purchaseKey }); setPurchaseOpen(true); }}>
        Purchase
      </Button>
      <Button variant="secondary" onClick={() => { redeemForm.reset({ quantity: "", payment_account_id: "", reason: "", idempotency_key: redeemKey }); setRedeemOpen(true); }}>
        Redeem
      </Button>

      {/* Purchase — direct (no maker-checker) */}
      {purchaseOpen ? (
        <FormDialog
          title="Purchase shares"
          description="Buy shares into this account."
          onDismiss={() => setPurchaseOpen(false)}
          onSubmit={purchaseForm.handleSubmit((values) => purchaseMutation.mutate(values))}
          footer={
            <>
              <Button type="button" variant="ghost" onClick={() => setPurchaseOpen(false)}>Cancel</Button>
              <Button type="submit" disabled={purchaseMutation.isPending}>Post purchase</Button>
            </>
          }
        >
          <FormField control={purchaseForm.control} name="quantity" label="Quantity" required
            render={({ field, id, describedBy, invalid }) => (
              <Input id={id} inputMode="numeric" aria-describedby={describedBy}
                aria-invalid={invalid} {...field} />
            )} />
          <FormField control={purchaseForm.control} name="payment_account_id" label="Cash / payment GL account" required
            render={({ field, id, describedBy, invalid }) => glSelect(field, id, describedBy, invalid)} />
        </FormDialog>
      ) : null}

      {/* Redeem — maker-checker */}
      {redeemOpen ? (
        <FormDialog
          title="Redeem shares"
          description="This creates an approval request; the redemption posts once another operator approves it."
          onDismiss={() => setRedeemOpen(false)}
          onSubmit={redeemForm.handleSubmit((values) => {
            setPendingRedeem(values);
            setRedeemOpen(false);
            setRedeemConfirm(true);
          })}
          footer={
            <>
              <Button type="button" variant="ghost" onClick={() => setRedeemOpen(false)}>Cancel</Button>
              <Button type="submit">Request redemption</Button>
            </>
          }
        >
          <FormField control={redeemForm.control} name="quantity" label="Quantity" required
            render={({ field, id, describedBy, invalid }) => (
              <Input id={id} inputMode="numeric" aria-describedby={describedBy}
                aria-invalid={invalid} {...field} />
            )} />
          <FormField control={redeemForm.control} name="payment_account_id" label="Cash / payment GL account" required
            render={({ field, id, describedBy, invalid }) => glSelect(field, id, describedBy, invalid)} />
          <FormField control={redeemForm.control} name="reason" label="Reason"
            render={({ field, id, describedBy, invalid }) => (
              <Textarea id={id} rows={2} aria-describedby={describedBy} aria-invalid={invalid} {...field} />
            )} />
        </FormDialog>
      ) : null}

      <MakerCheckerConfirmDialog
        open={redeemConfirm}
        onOpenChange={(o) => { setRedeemConfirm(o); if (!o) setPendingRedeem(null); }}
        operationLabel="share redemption"
        subjectLabel={pendingRedeem ? `${pendingRedeem.quantity} shares` : ""}
        busy={redeemMutation.isPending}
        onConfirm={() => { if (pendingRedeem) redeemMutation.mutate(pendingRedeem); }}
      />
    </div>
  );
}
