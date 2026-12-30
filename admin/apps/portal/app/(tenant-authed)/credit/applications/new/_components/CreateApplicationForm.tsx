// admin/apps/portal/app/(tenant-authed)/credit/applications/new/_components/CreateApplicationForm.tsx
"use client";

import { useState } from "react";
import { useRouter } from "next/navigation";
import { useForm } from "react-hook-form";
import { zodResolver } from "@hookform/resolvers/zod";
import {
  Button,
  FormDialog,
  FormField,
  FormSection,
  Input,
  MoneyInput,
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
  loanApplicationSchema,
  type LoanApplicationInput,
  type LoanApplicationOut,
  type AccountUse,
} from "@sacco/schemas";
import { useAuth } from "@/auth/use-auth";
import { GlAccountSelect } from "@/components/GlAccountSelect";
import { onlyAccountFor, type GlAccountOption } from "@/lib/gl-accounts";
import { apiErrorMessage } from "@/lib/api-error";

export interface MemberOption {
  id: string;
  full_name: string;
  member_number: string;
}
export interface ProductOption {
  id: string;
  name: string;
  /** Where this product may be paid out; the API refuses any other. */
  disbursement_destinations: string[];
}
type Destination = LoanApplicationInput["disbursement_destination"];
const DESTINATIONS: { value: Destination; label: string }[] = [
  { value: "member_savings", label: "Member savings" },
  { value: "cash", label: "Cash" },
  { value: "internal_gl", label: "Internal GL" },
];
const payoutUse = (destination: string): AccountUse =>
  destination === "cash" ? "cash_payment" : "loan_payout_internal";

export function CreateApplicationForm({
  members,
  products,
  glAccounts,
  defaultMemberId,
}: {
  members: MemberOption[];
  products: ProductOption[];
  glAccounts: GlAccountOption[];
  defaultMemberId?: string;
}) {
  const router = useRouter();
  const { resources } = useAuth();
  const payoutDefault = (destination: string) =>
    destination === "member_savings"
      ? undefined
      : (onlyAccountFor(glAccounts, payoutUse(destination))?.id ?? "");
  const [idemKey] = useState(() => crypto.randomUUID());

  const form = useForm<LoanApplicationInput>({
    resolver: zodResolver(loanApplicationSchema),
    defaultValues: {
      loan_product_id: "",
      member_id: defaultMemberId ?? "",
      requested_amount: "",
      requested_term_periods: "",
      purpose: "",
      disbursement_destination: "cash",
      disbursement_account_id: payoutDefault("cash"),
      idempotency_key: idemKey,
    },
  });
  const product = products.find((p) => p.id === form.watch("loan_product_id"));
  const destination = form.watch("disbursement_destination");
  const destinations = DESTINATIONS.filter(
    (d) => !product || product.disbursement_destinations.includes(d.value),
  );
  const chooseDestination = (next: Destination) => {
    form.setValue("disbursement_destination", next);
    // The other destination's accounts don't apply any more.
    form.setValue("disbursement_account_id", payoutDefault(next));
  };

  const mutation = useTypedMutation<LoanApplicationOut, LoanApplicationInput>(
    async (vars) => {
      const res = await (
        resources.credit.createApplication(vars) as Promise<{
          data?: LoanApplicationOut;
          error?: unknown;
        }>
      );
      if (res.error) throw res.error;
      return res.data as LoanApplicationOut;
    },
    {
      onSuccess: (data) => {
        toast.success("Application submitted");
        router.push(`/credit/applications/${data.id}`);
      },
      onError: (error) => {
        toast.error("The application was not submitted", {
          description: apiErrorMessage(error, "Please try again."),
        });
      },
    },
  );

  return (
    <FormDialog
      title="New loan application"
      description="Capture a member's loan request for review and approval."
      onDismiss={() => router.back()}
      onSubmit={form.handleSubmit((values) => mutation.mutate(values))}
      footer={
        <>
          <Button type="button" variant="ghost" onClick={() => router.back()}>
            Cancel
          </Button>
          <Button type="submit" disabled={mutation.isPending}>
            Submit application
          </Button>
        </>
      }
    >
      <FormSection columns={2}>
      <FormField control={form.control} name="loan_product_id" label="Product" required
        render={({ field, id, describedBy, invalid }) => (
          <Select value={field.value} onValueChange={(productId) => {
            field.onChange(productId);
            const allowed = products.find((p) => p.id === productId)?.disbursement_destinations ?? [];
            const first = DESTINATIONS.find((d) => allowed.includes(d.value));
            if (first && !allowed.includes(destination)) chooseDestination(first.value);
          }}>
            <SelectTrigger id={id} aria-describedby={describedBy} aria-invalid={invalid}>
              <SelectValue placeholder="Choose a product…" />
            </SelectTrigger>
            <SelectContent>
              {products.map((p) => (
                <SelectItem key={p.id} value={p.id}>{p.name}</SelectItem>
              ))}
            </SelectContent>
          </Select>
        )} />
      <FormField control={form.control} name="member_id" label="Member" required
        render={({ field, id, describedBy, invalid }) => (
          <Select value={field.value} onValueChange={field.onChange}>
            <SelectTrigger id={id} aria-describedby={describedBy} aria-invalid={invalid}>
              <SelectValue placeholder="Choose a member…" />
            </SelectTrigger>
            <SelectContent>
              {members.map((m) => (
                <SelectItem key={m.id} value={m.id}>{m.full_name} ({m.member_number})</SelectItem>
              ))}
            </SelectContent>
          </Select>
        )} />
      <FormField control={form.control} name="requested_amount" label="Requested amount" required
        render={({ field, id, describedBy, invalid }) => (
          <MoneyInput id={id} aria-describedby={describedBy} aria-invalid={invalid}
            value={field.value ?? ""} onValueChange={field.onChange}
            onBlur={field.onBlur} name={field.name} ref={field.ref} />
        )} />
      <FormField control={form.control} name="requested_term_periods" label="Term (periods)" required
        render={({ field, id, describedBy, invalid }) => (
          <Input id={id} inputMode="numeric" aria-describedby={describedBy}
            aria-invalid={invalid} {...field} />
        )} />
      <FormField control={form.control} name="purpose" label="Purpose" required className="sm:col-span-2"
        render={({ field, id, describedBy, invalid }) => (
          <Textarea id={id} rows={2} aria-describedby={describedBy} aria-invalid={invalid} {...field} />
        )} />
      <FormField control={form.control} name="disbursement_destination" label="Disbursement destination" required
        render={({ field, id, describedBy, invalid }) => (
          <Select value={field.value} onValueChange={(next) => chooseDestination(next as Destination)}>
            <SelectTrigger id={id} aria-describedby={describedBy} aria-invalid={invalid}>
              <SelectValue placeholder="Choose…" />
            </SelectTrigger>
            <SelectContent>
              {destinations.map((d) => (
                <SelectItem key={d.value} value={d.value}>{d.label}</SelectItem>
              ))}
            </SelectContent>
          </Select>
        )} />
      {destination === "member_savings" ? (
        <p className="self-end text-[var(--text-secondary)]">
          Paid into the member&apos;s savings. The account is chosen at payout.
        </p>
      ) : (
      <FormField control={form.control} name="disbursement_account_id" label="Disbursement account" required
        render={({ field, id, describedBy, invalid }) => (
          <GlAccountSelect id={id} accounts={glAccounts} use={payoutUse(destination)}
            value={field.value ?? ""} onChange={field.onChange}
            describedBy={describedBy} invalid={invalid} />
        )} />
      )}
      </FormSection>
    </FormDialog>
  );
}
