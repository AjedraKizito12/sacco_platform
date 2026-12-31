// admin/apps/portal/app/(tenant-authed)/credit/applications/[id]/_components/GuarantorsSection.tsx
"use client";

import { useState } from "react";
import { useRouter } from "next/navigation";
import { useForm } from "react-hook-form";
import { zodResolver } from "@hookform/resolvers/zod";
import {
  Button,
  Card,
  Checkbox,
  ConfirmDialog,
  FormDialog,
  FormField,
  Money,
  StatusBadge,
  toast,
} from "@sacco/ui";
import { useTypedMutation } from "@sacco/api-client";
import {
  guarantorNominateSchema,
  type GuarantorNominateInput,
  type GuarantorCheckOut,
} from "@sacco/schemas";
import { useAuth } from "@/auth/use-auth";
import { apiErrorMessage } from "@/lib/api-error";

export interface MemberOption {
  id: string;
  full_name: string;
  member_number: string;
}

export function GuarantorsSection({
  applicationId,
  check,
  members,
  canEdit,
}: {
  applicationId: string;
  /** Undefined when it could not be loaded. */
  check: GuarantorCheckOut | undefined;
  /** Who could guarantee this loan: active members other than the borrower. */
  members: MemberOption[];
  /** The application still waits for a decision, and this person prepares loans. */
  canEdit: boolean;
}) {
  const router = useRouter();
  const { resources } = useAuth();
  const guarantors = check?.guarantors ?? [];
  const openPlaces = canEdit ? (check?.open_places ?? 0) : 0;
  const isReplacing = guarantors.some((g) => g.status === "declined");

  const [nominateOpen, setNominateOpen] = useState(false);
  const [consent, setConsent] = useState<
    { guarantorId: string; memberId: string; action: "accept" | "decline" } | null
  >(null);

  const nominatable = members.filter(
    (m) => !guarantors.some((g) => g.guarantor_member_id === m.id),
  );

  const nominateForm = useForm<GuarantorNominateInput>({
    resolver: zodResolver(guarantorNominateSchema),
    defaultValues: { guarantor_member_ids: [] },
  });

  const addMutation = useTypedMutation<unknown, GuarantorNominateInput>(
    async (vars) => {
      const res = await (
        resources.credit.addGuarantor(applicationId, vars) as Promise<{
          data?: unknown;
          error?: unknown;
        }>
      );
      if (res.error) throw res.error;
      return res.data;
    },
    {
      onSuccess: () => {
        toast.success("Guarantors added");
        setNominateOpen(false);
        nominateForm.reset({ guarantor_member_ids: [] });
        router.refresh();
      },
      onError: (error) => {
        toast.error("The guarantors were not added", {
          description: apiErrorMessage(error, "Please try again."),
        });
      },
    },
  );

  const consentMutation = useTypedMutation<
    unknown,
    { guarantorId: string; memberId: string; action: "accept" | "decline" }
  >(
    async (vars) => {
      const call =
        vars.action === "accept"
          ? resources.credit.acceptGuarantor
          : resources.credit.declineGuarantor;
      const res = await (call(vars.guarantorId, {
        guarantor_member_id: vars.memberId,
      }) as Promise<{ data?: unknown; error?: unknown }>);
      if (res.error) throw res.error;
      return res.data;
    },
    {
      onSuccess: (_data, vars) => {
        toast.success(vars.action === "accept" ? "Guarantor accepted" : "Guarantor declined");
        setConsent(null);
        router.refresh();
      },
      onError: (error) => {
        toast.error("The action failed", {
          description: apiErrorMessage(error, "Please try again."),
        });
      },
    },
  );

  if (check && check.required === 0 && guarantors.length === 0) return null;

  const people = (n: number) => `${n} ${n === 1 ? "guarantor" : "guarantors"}`;
  const buttonLabel = `${isReplacing ? "Replace" : "Add"} ${
    openPlaces === 1 ? "guarantor" : "guarantors"
  }`;
  const selected = nominateForm.watch("guarantor_member_ids").length;

  return (
    <Card className="flex flex-col gap-3 p-6">
      <div className="flex items-center justify-between">
        <div className="flex flex-col">
          <h2 className="text-[var(--text-h5)] font-semibold">Guarantors</h2>
          {check ? (
            <p className="text-[var(--text-secondary)]">
              This loan product needs {people(check.required)}.
            </p>
          ) : null}
        </div>
        {openPlaces > 0 ? (
          <Button
            variant="secondary"
            onClick={() => setNominateOpen(true)}
            disabled={nominatable.length < openPlaces}
          >
            {buttonLabel}
          </Button>
        ) : null}
      </div>
      {openPlaces > nominatable.length ? (
        <p className="text-[var(--text-secondary)]">
          There are not enough active members left to nominate.
        </p>
      ) : null}

      {!check ? (
        <p className="text-[var(--text-secondary)]">
          The guarantors could not be loaded. Reload the page to try again.
        </p>
      ) : guarantors.length === 0 ? (
        <p className="text-[var(--text-secondary)]">No guarantors nominated.</p>
      ) : (
        <ul className="flex flex-col divide-y divide-[var(--border-subtle)]">
          {guarantors.map((g) => (
            <li key={g.id} className="flex items-center justify-between gap-4 py-3">
              <div className="flex flex-col">
                <span className="font-medium">
                  {g.member_number ? `${g.name} (${g.member_number})` : g.name}
                </span>
                <span className="text-[var(--text-secondary)]">
                  Pledge: <Money amount={g.guaranteed_amount} />
                </span>
                {g.problem ? (
                  <span className="text-[13px] text-[var(--text-danger)]">{g.problem}</span>
                ) : g.covered ? (
                  <span className="text-[13px] text-[var(--text-success)]">
                    Savings cover this pledge
                  </span>
                ) : null}
              </div>
              <div className="flex items-center gap-3">
                <StatusBadge entity="guarantor" status={g.status} />
                {canEdit && g.status === "nominated" ? (
                  <>
                    <Button
                      onClick={() =>
                        setConsent({ guarantorId: g.id, memberId: g.guarantor_member_id, action: "accept" })
                      }
                    >
                      Accept
                    </Button>
                    <Button
                      variant="secondary"
                      onClick={() =>
                        setConsent({ guarantorId: g.id, memberId: g.guarantor_member_id, action: "decline" })
                      }
                    >
                      Decline
                    </Button>
                  </>
                ) : null}
              </div>
            </li>
          ))}
        </ul>
      )}

      <ConfirmDialog
        open={consent !== null}
        onOpenChange={(o) => { if (!o) setConsent(null); }}
        title={consent?.action === "decline" ? "Decline guarantor" : "Accept guarantor"}
        description={
          consent?.action === "decline"
            ? "Record that this member has declined to guarantee the loan."
            : "Record that this member has consented to guarantee the loan. Their pledge is held from their savings once the loan is paid out."
        }
        confirmLabel={consent?.action === "decline" ? "Decline" : "Accept"}
        destructive={consent?.action === "decline"}
        busy={consentMutation.isPending}
        onConfirm={() => { if (consent) consentMutation.mutate(consent); }}
      />

      {nominateOpen ? (
        <FormDialog
          title={buttonLabel}
          description={`Choose ${openPlaces} ${
            openPlaces === 1 ? "member" : "members"
          } to guarantee this loan.`}
          onDismiss={() => setNominateOpen(false)}
          onSubmit={nominateForm.handleSubmit((values) => addMutation.mutate(values))}
          footer={
            <>
              <Button type="button" variant="ghost" onClick={() => setNominateOpen(false)}>
                Cancel
              </Button>
              <Button type="submit" disabled={addMutation.isPending || selected !== openPlaces}>
                {addMutation.isPending ? "Adding…" : "Add selected"}
              </Button>
            </>
          }
        >
          <FormField control={nominateForm.control} name="guarantor_member_ids" label="Members" required
            render={({ field }) => (
              <div className="-mx-2 flex max-h-80 flex-col gap-0.5 overflow-y-auto">
                {nominatable.map((m) => {
                  const current = (field.value ?? []) as string[];
                  const checked = current.includes(m.id);
                  return (
                    <label
                      key={m.id}
                      htmlFor={`nominate-${m.id}`}
                      className="flex cursor-pointer items-center gap-3 rounded-[var(--radius-md)] px-2 py-2 hover:bg-[var(--surface-hover)]"
                    >
                      <Checkbox
                        id={`nominate-${m.id}`}
                        checked={checked}
                        disabled={!checked && openPlaces > 1 && current.length >= openPlaces}
                        onCheckedChange={(c) => {
                          // With one place, choosing somebody else moves the choice.
                          const next = new Set<string>(openPlaces === 1 ? [] : current);
                          if (c) next.add(m.id);
                          else next.delete(m.id);
                          field.onChange([...next]);
                        }}
                      />
                      <span className="flex flex-col">
                        <span className="text-sm text-[var(--text-primary)]">{m.full_name}</span>
                        <span className="text-xs text-[var(--text-secondary)]">{m.member_number}</span>
                      </span>
                    </label>
                  );
                })}
              </div>
            )} />
        </FormDialog>
      ) : null}
    </Card>
  );
}
