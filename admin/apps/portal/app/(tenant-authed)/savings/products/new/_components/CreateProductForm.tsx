// admin/apps/portal/app/(tenant-authed)/savings/products/new/_components/CreateProductForm.tsx
"use client";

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
  PercentageInput,
  toast,
} from "@sacco/ui";
import { useTypedMutation } from "@sacco/api-client";
import {
  savingsProductSchema,
  type SavingsProductInput,
  type SavingsProductOut,
} from "@sacco/schemas";
import { useAuth } from "@/auth/use-auth";
import { GlAccountSelect } from "@/components/GlAccountSelect";
import { onlyAccountFor, type GlAccountOption } from "@/lib/gl-accounts";
import { apiErrorMessage } from "@/lib/api-error";

export function CreateProductForm({ glAccounts }: { glAccounts: GlAccountOption[] }) {
  const router = useRouter();
  const { resources } = useAuth();

  const form = useForm<SavingsProductInput>({
    resolver: zodResolver(savingsProductSchema),
    defaultValues: {
      name: "",
      interest_rate: "",
      minimum_balance: "",
      liability_account_id: onlyAccountFor(glAccounts, "savings_liability")?.id ?? "",
    },
  });

  const mutation = useTypedMutation<SavingsProductOut, SavingsProductInput>(
    async (vars) => {
      const res = await (
        resources.savings.createProduct(vars) as Promise<{
          data?: SavingsProductOut;
          error?: unknown;
        }>
      );
      if (res.error) throw res.error;
      return res.data as SavingsProductOut;
    },
    {
      onSuccess: () => {
        toast.success("Product created");
        router.push("/savings");
      },
      onError: (error) => {
        toast.error("The product was not created", {
          description: apiErrorMessage(error, "Please try again."),
        });
      },
    },
  );

  return (
    <FormDialog
      title="Create savings product"
      description="Define the terms a new savings account inherits at opening."
      onDismiss={() => router.back()}
      onSubmit={form.handleSubmit((values) => mutation.mutate(values))}
      footer={
        <>
          <Button type="button" variant="ghost" onClick={() => router.back()}>
            Cancel
          </Button>
          <Button type="submit" disabled={mutation.isPending}>
            Create product
          </Button>
        </>
      }
    >
      <FormSection columns={2}>
      <FormField control={form.control} name="name" label="Name" required className="sm:col-span-2"
        render={({ field, id, describedBy, invalid }) => (
          <Input id={id} aria-describedby={describedBy} aria-invalid={invalid} {...field} />
        )} />
      <FormField control={form.control} name="interest_rate" label="Interest rate (%)" required
        render={({ field, id, describedBy, invalid }) => (
          <PercentageInput id={id} aria-describedby={describedBy} aria-invalid={invalid}
            value={field.value ?? ""} onValueChange={field.onChange}
            onBlur={field.onBlur} name={field.name} ref={field.ref} />
        )} />
      <FormField control={form.control} name="minimum_balance" label="Minimum balance" required
        render={({ field, id, describedBy, invalid }) => (
          <MoneyInput id={id} aria-describedby={describedBy} aria-invalid={invalid}
            value={field.value ?? ""} onValueChange={field.onChange}
            onBlur={field.onBlur} name={field.name} ref={field.ref} />
        )} />
      <FormField control={form.control} name="liability_account_id" label="Liability GL account" required className="sm:col-span-2"
        render={({ field, id, describedBy, invalid }) => (
          <GlAccountSelect id={id} accounts={glAccounts} use="savings_liability"
            value={field.value} onChange={field.onChange}
            describedBy={describedBy} invalid={invalid} />
        )} />
      </FormSection>
    </FormDialog>
  );
}
