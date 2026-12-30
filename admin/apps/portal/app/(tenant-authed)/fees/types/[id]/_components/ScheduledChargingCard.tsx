// admin/apps/portal/app/(tenant-authed)/fees/types/[id]/_components/ScheduledChargingCard.tsx
"use client";

import { useState, type ReactNode } from "react";
import { useRouter } from "next/navigation";
import { useForm } from "react-hook-form";
import { zodResolver } from "@hookform/resolvers/zod";
import {
  Button,
  Card,
  ConfirmDialog,
  Count,
  DateInput,
  FormField,
  FormattedDate,
  Money,
  StatusBadge,
  toast,
} from "@sacco/ui";
import { useTypedMutation } from "@sacco/api-client";
import {
  feeChargingConfirmSchema,
  type FeeChargingConfirmInput,
  type FeeChargingPreviewOut,
  type FeeTypeOut,
} from "@sacco/schemas";
import { useAuth } from "@/auth/use-auth";
import { apiErrorMessage } from "@/lib/api-error";

type ApiResult<T> = Promise<{ data?: T; error?: unknown }>;

function Row({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="flex justify-between gap-4">
      <span className="text-[var(--text-secondary)]">{label}</span>
      <span className="text-right">{children}</span>
    </div>
  );
}

function Explanation({ feeType }: { feeType: FeeTypeOut }) {
  const start = feeType.charging_starts_on;
  switch (feeType.charging_status) {
    case "charging":
      return start ? (
        <>
          Members have been charged automatically since <FormattedDate value={start} />. To stop,
          make the fee inactive below.
        </>
      ) : null;
    case "starts_later":
      return start ? (
        <>
          Nobody has been charged on this schedule yet. Active members will be charged on{" "}
          <FormattedDate value={start} />.
        </>
      ) : null;
    case "off":
      return (
        <>
          This fee is inactive, so nobody is charged. If it is made active again, a start date
          must be confirmed first.
        </>
      );
    default:
      return (
        <>
          Nobody is being charged. This fee waits until a SACCO admin checks the figures and
          confirms a start date.
        </>
      );
  }
}

function CloseChargesWarning({ preview }: { preview: FeeChargingPreviewOut }) {
  return (
    <>
      Members would be charged twice close together: on{" "}
      <FormattedDate value={preview.first_charge_on} /> and again on{" "}
      <FormattedDate value={preview.next_charge_on} />. To avoid that, start on{" "}
      <FormattedDate value={preview.next_charge_on} /> instead.
    </>
  );
}

export interface ScheduledChargingCardProps {
  feeType: FeeTypeOut;
  /** Only a SACCO admin can see the figures and confirm (the API enforces it). */
  canConfirm: boolean;
  preview: FeeChargingPreviewOut | null;
  /** Why the figures could not be worked out. */
  previewError: string | null;
}

export function ScheduledChargingCard({
  feeType,
  canConfirm,
  preview,
  previewError,
}: ScheduledChargingCardProps) {
  if (!feeType.charging_status) return null;
  const waiting =
    feeType.charging_status === "not_confirmed" || feeType.charging_status === "starts_later";

  return (
    <Card className="flex flex-col gap-4 p-6">
      <div className="flex items-center justify-between gap-4">
        <h2 className="text-[var(--text-h5)] font-semibold">Automatic charging</h2>
        <StatusBadge entity="fee_charging" status={feeType.charging_status} />
      </div>
      <p className="text-[var(--text-secondary)]">
        <Explanation feeType={feeType} />
      </p>
      {waiting && canConfirm ? (
        preview ? (
          <ConfirmCharging feeType={feeType} initialPreview={preview} />
        ) : (
          <p role="alert">{previewError ?? "The figures could not be loaded."}</p>
        )
      ) : null}
    </Card>
  );
}

function ConfirmCharging({
  feeType,
  initialPreview,
}: {
  feeType: FeeTypeOut;
  initialPreview: FeeChargingPreviewOut;
}) {
  const router = useRouter();
  const { resources } = useAuth();
  const [preview, setPreview] = useState<FeeChargingPreviewOut | null>(initialPreview);
  const [open, setOpen] = useState(false);

  const form = useForm<FeeChargingConfirmInput>({
    resolver: zodResolver(feeChargingConfirmSchema),
    defaultValues: { starts_on: initialPreview.first_charge_on },
  });
  const startsOn = form.watch("starts_on");
  // Figures for another date are never shown or confirmed.
  const current = preview?.first_charge_on === startsOn ? preview : null;

  const refreshPreview = useTypedMutation<FeeChargingPreviewOut, string>(
    async (date) => {
      const res = await (resources.fees.previewCharging(
        feeType.id,
        date,
      ) as ApiResult<FeeChargingPreviewOut>);
      if (res.error) throw res.error;
      return res.data as FeeChargingPreviewOut;
    },
    {
      onSuccess: (data) => setPreview(data),
      onError: (error, date) => {
        if (form.getValues("starts_on") !== date) return;
        form.setError("starts_on", {
          message: apiErrorMessage(error, "The figures could not be loaded. Please try again."),
        });
      },
    },
  );

  const confirm = useTypedMutation<FeeTypeOut, FeeChargingConfirmInput>(
    async (body) => {
      const res = await (resources.fees.confirmCharging(feeType.id, {
        ...body,
      }) as ApiResult<FeeTypeOut>);
      if (res.error) throw res.error;
      return res.data as FeeTypeOut;
    },
    {
      onSuccess: () => {
        setOpen(false);
        toast.success("Start date confirmed");
        router.refresh();
      },
      onError: (error) => {
        setOpen(false);
        toast.error("The start date was not confirmed", {
          description: apiErrorMessage(error, "Please try again."),
        });
      },
    },
  );

  return (
    <form
      noValidate
      className="flex flex-col gap-4"
      onSubmit={form.handleSubmit(() => setOpen(true))}
    >
      <FormField
        control={form.control}
        name="starts_on"
        label="First charge date"
        required
        render={({ field, id, describedBy, invalid }) => (
          <DateInput
            id={id}
            aria-describedby={describedBy}
            aria-invalid={invalid}
            value={field.value}
            onValueChange={(next) => {
              if (next === field.value) return;
              field.onChange(next);
              form.clearErrors("starts_on");
              if (next) refreshPreview.mutate(next);
            }}
            onBlur={field.onBlur}
            name={field.name}
            ref={field.ref}
          />
        )}
      />
      {current ? (
        <div className="flex flex-col gap-3" aria-live="polite">
          <Row label="Active members today">
            <Count value={current.active_members} />
          </Row>
          <Row label="Members who would be charged">
            <Count value={current.members_to_charge} />
          </Row>
          <Row label="Amount each">
            <Money amount={current.amount_each} currency={current.currency} />
          </Row>
          <Row label="Total">
            <Money amount={current.total} currency={current.currency} />
          </Row>
          <Row label="Covers">
            <FormattedDate value={current.period_start} /> to{" "}
            <FormattedDate value={current.period_end} />
          </Row>
          <Row label="Next charge">
            <FormattedDate value={current.next_charge_on} />
          </Row>
          {current.next_charge_soon ? (
            <p
              role="alert"
              className="rounded-[var(--radius-md)] border border-[var(--text-warning)] bg-[var(--status-warning-bg)] px-4 py-3 text-[var(--text-primary)]"
            >
              <CloseChargesWarning preview={current} />
            </p>
          ) : null}
          <p className="text-[var(--text-secondary)]">
            The final figures depend on who is active on the day.
          </p>
        </div>
      ) : null}
      <div>
        <Button type="submit" disabled={!current || confirm.isPending}>
          {feeType.charging_status === "starts_later" ? "Change start date" : "Confirm start date"}
        </Button>
      </div>
      {current ? (
        <ConfirmDialog
          open={open}
          onOpenChange={setOpen}
          title={`Start charging ${feeType.name}?`}
          description={
            <>
              On <FormattedDate value={current.first_charge_on} />,{" "}
              <Count value={current.members_to_charge} /> members would be charged{" "}
              <Money amount={current.amount_each} currency={current.currency} /> each, a total of{" "}
              <Money amount={current.total} currency={current.currency} />. The next charge is on{" "}
              <FormattedDate value={current.next_charge_on} />, then every year on that date.
              {current.next_charge_soon ? (
                <strong className="mt-2 block">
                  <CloseChargesWarning preview={current} />
                </strong>
              ) : null}
            </>
          }
          confirmLabel="Start charging"
          busy={confirm.isPending}
          onConfirm={() => confirm.mutate({ starts_on: current.first_charge_on })}
        />
      ) : null}
    </form>
  );
}
