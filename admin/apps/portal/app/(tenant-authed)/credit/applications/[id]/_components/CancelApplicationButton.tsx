// admin/apps/portal/app/(tenant-authed)/credit/applications/[id]/_components/CancelApplicationButton.tsx
"use client";

import { useState } from "react";
import { useRouter } from "next/navigation";
import { useForm } from "react-hook-form";
import { zodResolver } from "@hookform/resolvers/zod";
import { Button, FormDialog, FormField, Textarea, toast } from "@sacco/ui";
import { useTypedMutation } from "@sacco/api-client";
import { loanApplicationCancelSchema, type LoanApplicationCancelInput } from "@sacco/schemas";
import { useAuth } from "@/auth/use-auth";
import { apiErrorMessage } from "@/lib/api-error";

/** Calls off an approved loan that has not been paid out. */
export function CancelApplicationButton({ applicationId }: { applicationId: string }) {
  const router = useRouter();
  const { resources } = useAuth();
  const [open, setOpen] = useState(false);

  const form = useForm<LoanApplicationCancelInput>({
    resolver: zodResolver(loanApplicationCancelSchema),
    defaultValues: { reason: "" },
  });

  const mutation = useTypedMutation<unknown, LoanApplicationCancelInput>(
    async (vars) => {
      const res = await (
        resources.credit.cancelApplication(applicationId, vars) as Promise<{
          data?: unknown;
          error?: unknown;
        }>
      );
      if (res.error) throw res.error;
      return res.data;
    },
    {
      onSuccess: () => {
        toast.success("Application cancelled");
        setOpen(false);
        router.refresh();
      },
      onError: (error) => {
        toast.error("The application was not cancelled", {
          description: apiErrorMessage(error, "Please try again."),
        });
      },
    },
  );

  return (
    <>
      <Button variant="secondary" onClick={() => setOpen(true)}>Cancel application</Button>
      {open ? (
        <FormDialog
          title="Cancel application"
          description="The loan will not be paid out. This can't be undone; the member can apply again."
          onDismiss={() => setOpen(false)}
          onSubmit={form.handleSubmit((values) => mutation.mutate(values))}
          footer={
            <>
              <Button type="button" variant="ghost" onClick={() => setOpen(false)}>
                Keep application
              </Button>
              <Button type="submit" variant="destructive" disabled={mutation.isPending}>
                Confirm cancellation
              </Button>
            </>
          }
        >
          <FormField control={form.control} name="reason" label="Reason" required
            render={({ field, id, describedBy, invalid }) => (
              <Textarea id={id} rows={3} aria-describedby={describedBy} aria-invalid={invalid} {...field} />
            )} />
        </FormDialog>
      ) : null}
    </>
  );
}
