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
import { feeWaiverSchema, type FeeWaiverInput } from "@sacco/schemas";
import { StaffGuard } from "@/auth/PermissionGuard";
import { useAuth } from "@/auth/use-auth";
import { toastPostError, useIdempotencyKey } from "@/lib/idempotency";

export function RequestWaiverButton({
  assessmentId,
  owed,
  forLoan,
}: {
  assessmentId: string;
  owed: string;
  forLoan: boolean;
}) {
  const router = useRouter();
  const { resources } = useAuth();
  const name = forLoan ? "penalty" : "fee";
  const [step, setStep] = useState<"closed" | "reason" | "confirm">("closed");
  const [key, renewKey] = useIdempotencyKey();
  const form = useForm<FeeWaiverInput>({
    resolver: zodResolver(feeWaiverSchema),
    defaultValues: { reason: "" },
  });

  const finish = () => {
    setStep("closed");
    form.reset({ reason: "" });
    renewKey();
    router.refresh();
  };

  const mutation = useTypedMutation<unknown, FeeWaiverInput>(
    async ({ reason }) => {
      const res = await (resources.fees.requestWaiver(assessmentId, {
        reason,
        idempotency_key: key,
      }) as Promise<{ data?: unknown; error?: unknown }>);
      if (res.error) throw res.error;
      return res.data;
    },
    {
      onSuccess: () => {
        toast.success("Waiver requested — pending approval");
        finish();
      },
      onError: (error) => {
        toastPostError(error, { title: "The waiver was not requested", onConflict: finish });
      },
    },
  );

  return (
    <StaffGuard anyOf={["fees.waive_request"]}>
      <Button variant="secondary" onClick={() => setStep("reason")}>
        Request waiver
      </Button>

      {step === "reason" ? (
        <FormDialog
          title={`Waive this ${name}`}
          description="This creates an approval request; nothing changes until another person approves it."
          onDismiss={() => setStep("closed")}
          onSubmit={form.handleSubmit(() => setStep("confirm"))}
          footer={
            <>
              <Button type="button" variant="ghost" onClick={() => setStep("closed")}>
                Cancel
              </Button>
              <Button type="submit">Request waiver</Button>
            </>
          }
        >
          <p className="text-[var(--text-secondary)]">
            The <Money amount={owed} /> still owed is forgiven. What was already paid stays paid. A
            waiver can&apos;t be undone.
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
        operationLabel="waiver"
        subjectLabel={`${owed} still owed on this ${name}`}
        busy={mutation.isPending}
        onConfirm={() => mutation.mutate(form.getValues())}
      />
    </StaffGuard>
  );
}
