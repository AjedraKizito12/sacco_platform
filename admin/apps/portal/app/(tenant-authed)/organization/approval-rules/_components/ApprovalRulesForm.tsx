"use client";

import { useRouter } from "next/navigation";
import { useForm } from "react-hook-form";
import { zodResolver } from "@hookform/resolvers/zod";
import { Button, Card, FormField, MoneyInput, toast } from "@sacco/ui";
import { queryKeys, useTypedMutation } from "@sacco/api-client";
import {
  approvalSettingsSchema,
  type ApprovalSettingsInput,
  type ApprovalSettingsOut,
} from "@sacco/schemas";
import { useAuth } from "@/auth/use-auth";
import { apiErrorMessage } from "@/lib/api-error";

/** The amount above which a request needs two different approvers. */
export function ApprovalRulesForm({ initial }: { initial: ApprovalSettingsOut }) {
  const router = useRouter();
  const { resources } = useAuth();
  const form = useForm<ApprovalSettingsInput>({
    resolver: zodResolver(approvalSettingsSchema),
    defaultValues: { two_approver_amount: initial.two_approver_amount ?? "" },
  });

  const mutation = useTypedMutation<ApprovalSettingsOut, ApprovalSettingsInput>(
    async ({ two_approver_amount }) => {
      const res = await (resources.makerChecker.putSettings({
        two_approver_amount: two_approver_amount || null,
      }) as Promise<{ data?: ApprovalSettingsOut; error?: unknown }>);
      if (res.error) throw res.error;
      return res.data!;
    },
    {
      invalidates: [queryKeys.approvals.root()],
      onSuccess: (data) => {
        toast.success(
          data.two_approver_amount === null
            ? "The two-approver rule is off"
            : "Approval rules saved",
        );
        router.refresh();
      },
      onError: (error) => {
        toast.error("The approval rules were not saved", {
          description: apiErrorMessage(error, "Please try again."),
        });
      },
    },
  );

  return (
    <Card className="max-w-xl p-6">
      <form
        noValidate
        className="flex flex-col gap-5"
        onSubmit={form.handleSubmit((values) => mutation.mutate(values))}
      >
        <FormField
          control={form.control}
          name="two_approver_amount"
          label="Two approvers above this amount"
          helpText="A request for more than this needs two different people to approve it. Leave it empty to switch the rule off. Requests already waiting keep the number they started with. A loan product can ask for more approvers, never fewer."
          render={({ field, id, describedBy, invalid }) => (
            <MoneyInput
              id={id}
              aria-describedby={describedBy}
              aria-invalid={invalid}
              value={field.value}
              onValueChange={field.onChange}
              onBlur={field.onBlur}
              name={field.name}
              ref={field.ref}
            />
          )}
        />
        <div>
          <Button type="submit" disabled={mutation.isPending}>Save approval rules</Button>
        </div>
      </form>
    </Card>
  );
}
