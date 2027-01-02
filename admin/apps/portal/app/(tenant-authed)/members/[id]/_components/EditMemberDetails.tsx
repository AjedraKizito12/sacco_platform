"use client";

import { useState } from "react";
import { useRouter } from "next/navigation";
import { useForm, type Control } from "react-hook-form";
import { zodResolver } from "@hookform/resolvers/zod";
import {
  Button,
  DateInput,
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
import { queryKeys, useTypedMutation } from "@sacco/api-client";
import {
  MEMBER_CONTACT_FIELDS,
  MEMBER_IDENTITY_FIELDS,
  memberCorrection,
  memberDetails,
  memberDetailsSchema,
  type MemberCorrection,
  type MemberDetailField,
  type MemberDetails,
  type MemberEditOut,
  type MemberOut,
} from "@sacco/schemas";
import { useAuth } from "@/auth/use-auth";
import { apiErrorMessage } from "@/lib/api-error";
import { toastPostError, useIdempotencyKey } from "@/lib/idempotency";

function DetailField({
  spec,
  control,
}: {
  spec: MemberDetailField;
  control: Control<MemberDetails>;
}) {
  return (
    <FormField
      control={control}
      name={spec.key}
      label={spec.label}
      render={({ field, id, describedBy, invalid }) => {
        const shared = { id, "aria-describedby": describedBy, "aria-invalid": invalid };
        if (spec.kind === "select") {
          return (
            <Select value={field.value ?? ""} onValueChange={field.onChange}>
              <SelectTrigger {...shared}>
                <SelectValue placeholder="Select…" />
              </SelectTrigger>
              <SelectContent>
                {(spec.options ?? []).map((o) => (
                  <SelectItem key={o.value} value={o.value}>
                    {o.label}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          );
        }
        if (spec.kind === "date") {
          return (
            <DateInput
              {...shared}
              value={field.value ?? ""}
              onValueChange={field.onChange}
              onBlur={field.onBlur}
              name={field.name}
              ref={field.ref}
            />
          );
        }
        if (spec.kind === "multiline") return <Textarea {...shared} {...field} />;
        return <Input {...shared} type={spec.kind} {...field} />;
      }}
    />
  );
}

/**
 * Both buttons open a fresh dialog each time, so a form always starts from the
 * details on the page, and "what I saw" is what really was on screen.
 */
export function EditContactButton({ member }: { member: MemberOut }) {
  const [open, setOpen] = useState(false);
  return (
    <>
      <Button variant="secondary" onClick={() => setOpen(true)}>
        Edit contact details
      </Button>
      {open ? <ContactDialog member={member} onClose={() => setOpen(false)} /> : null}
    </>
  );
}

function ContactDialog({ member, onClose }: { member: MemberOut; onClose: () => void }) {
  const router = useRouter();
  const { resources } = useAuth();
  const [original] = useState(() => memberDetails(member, MEMBER_CONTACT_FIELDS));
  const form = useForm<MemberDetails>({
    resolver: zodResolver(
      memberDetailsSchema(MEMBER_CONTACT_FIELDS, original, { withReason: false }),
    ),
    defaultValues: original,
  });
  const mutation = useTypedMutation<MemberEditOut, MemberCorrection>(
    async (body) => {
      const res = await (resources.members.edit(member.id, body) as Promise<{
        data?: MemberEditOut;
        error?: unknown;
      }>);
      if (res.error) throw res.error;
      return res.data as MemberEditOut;
    },
    {
      invalidates: [queryKeys.members.root()],
      onSuccess: ({ same_phone }) => {
        toast.success(
          "Contact details saved",
          same_phone.length > 0
            ? { description: `This phone number is also on ${same_phone.join(", ")}.` }
            : undefined,
        );
        onClose();
        router.refresh();
      },
      onError: (error) => {
        toast.error("The details were not saved", {
          description: apiErrorMessage(error, "Please try again."),
        });
      },
    },
  );

  return (
    <FormDialog
      title="Edit contact details"
      description="Saved at once. The old and new values are kept in the audit log."
      onDismiss={onClose}
      onSubmit={form.handleSubmit((values) => {
        const body = memberCorrection(MEMBER_CONTACT_FIELDS, original, values);
        if (body) mutation.mutate(body);
        else onClose();
      })}
      footer={
        <>
          <Button type="button" variant="ghost" onClick={onClose}>
            Cancel
          </Button>
          <Button type="submit" disabled={mutation.isPending}>
            Save
          </Button>
        </>
      }
    >
      {MEMBER_CONTACT_FIELDS.map((spec) => (
        <DetailField key={spec.key} spec={spec} control={form.control} />
      ))}
    </FormDialog>
  );
}

export function CorrectIdentityButton({ member }: { member: MemberOut }) {
  const [open, setOpen] = useState(false);
  return (
    <>
      <Button variant="secondary" onClick={() => setOpen(true)}>
        Request correction
      </Button>
      {open ? <IdentityDialog member={member} onClose={() => setOpen(false)} /> : null}
    </>
  );
}

function IdentityDialog({ member, onClose }: { member: MemberOut; onClose: () => void }) {
  const router = useRouter();
  const { resources } = useAuth();
  const [key] = useIdempotencyKey();
  const [original] = useState(() => memberDetails(member, MEMBER_IDENTITY_FIELDS));
  const [asking, setAsking] = useState<(MemberCorrection & { reason: string }) | null>(null);
  const form = useForm<MemberDetails>({
    resolver: zodResolver(
      memberDetailsSchema(MEMBER_IDENTITY_FIELDS, original, { withReason: true }),
    ),
    defaultValues: { ...original, reason: "" },
  });
  const finish = () => {
    onClose();
    router.refresh();
  };
  const mutation = useTypedMutation<unknown, MemberCorrection & { reason: string }>(
    async (body) => {
      const res = await (resources.members.requestIdentityChange(member.id, {
        ...body,
        idempotency_key: key,
      }) as Promise<{ data?: unknown; error?: unknown }>);
      if (res.error) throw res.error;
      return res.data;
    },
    {
      onSuccess: () => {
        toast.success("Correction requested — pending approval");
        finish();
      },
      onError: (error) => {
        toastPostError(error, { title: "The correction was not requested", onConflict: finish });
      },
    },
  );

  const fieldNames = MEMBER_IDENTITY_FIELDS.filter((f) => asking && f.key in asking.values)
    .map((f) => f.label.toLowerCase())
    .join(", ");

  return (
    <>
      {asking === null ? (
        <FormDialog
          title="Correct identity details"
          description="This creates an approval request. Nothing changes until another person approves it."
          onDismiss={onClose}
          onSubmit={form.handleSubmit((values) => {
            const body = memberCorrection(MEMBER_IDENTITY_FIELDS, original, values);
            if (body) setAsking({ ...body, reason: values["reason"] ?? "" });
            else toast.error("Nothing was changed", { description: "Correct a value first." });
          })}
          footer={
            <>
              <Button type="button" variant="ghost" onClick={onClose}>
                Cancel
              </Button>
              <Button type="submit">Request correction</Button>
            </>
          }
        >
          {MEMBER_IDENTITY_FIELDS.map((spec) => (
            <DetailField key={spec.key} spec={spec} control={form.control} />
          ))}
          <p className="text-[var(--text-secondary)]">
            Members sign in with their email. A new one signs them out and the old address is told.
          </p>
          <FormField
            control={form.control}
            name="reason"
            label="Reason"
            required
            helpText="Shown to the approver, for example which document you checked."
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
        open={asking !== null}
        onOpenChange={(open) => {
          if (!open) setAsking(null);
        }}
        operationLabel="correction"
        subjectLabel={`${fieldNames} of ${member.full_name}`}
        busy={mutation.isPending}
        onConfirm={() => {
          if (asking) mutation.mutate(asking);
        }}
      />
    </>
  );
}
