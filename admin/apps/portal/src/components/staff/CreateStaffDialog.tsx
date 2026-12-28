"use client";

import { useState } from "react";
import { useRouter } from "next/navigation";
import { useForm } from "react-hook-form";
import { zodResolver } from "@hookform/resolvers/zod";
import { Button, Checkbox, FormDialog, FormField, Input, toast } from "@sacco/ui";
import { useTypedMutation } from "@sacco/api-client";
import {
  tenantUserCreateSchema,
  type TenantUserCreateInput,
} from "@sacco/schemas";
import { apiErrorMessage } from "@/lib/api-error";
import { OneTimeModal } from "@/components/OneTimeModal";
import { SACCO_ADMIN_HELP } from "./copy";

export interface PasswordCode {
  password_reset_token: string;
  password_reset_expires_in: number;
}

interface CreatedToken {
  token: string;
  ttlSeconds: number;
}

/** Adds a person who can sign in, then shows their one-time password code. */
export function CreateStaffDialog({
  title,
  description,
  submitLabel,
  withRole,
  create,
  invalidates,
  listPath,
  codeInstructions,
}: {
  title: string;
  description: string;
  submitLabel: string;
  /** Offer the admin / account manager choice. */
  withRole: boolean;
  create: (vars: TenantUserCreateInput) => Promise<{ data?: PasswordCode; error?: unknown }>;
  invalidates: (readonly unknown[])[];
  listPath: string;
  codeInstructions: string;
}) {
  const router = useRouter();
  const [created, setCreated] = useState<CreatedToken | null>(null);

  const form = useForm<TenantUserCreateInput>({
    resolver: zodResolver(tenantUserCreateSchema),
    defaultValues: { email: "", full_name: "", is_admin: false },
  });

  const mutation = useTypedMutation<PasswordCode, TenantUserCreateInput>(
    async (vars) => {
      const res = await create(vars);
      if (res.error) throw res.error;
      return res.data!;
    },
    {
      invalidates,
      onSuccess: (data) => {
        setCreated({
          token: data.password_reset_token,
          ttlSeconds: data.password_reset_expires_in,
        });
      },
      onError: (error) => {
        toast.error("The person was not added", {
          description: apiErrorMessage(error, "Please try again."),
        });
      },
    },
  );

  return (
    <>
      <FormDialog
        title={title}
        description={description}
        className="max-w-lg"
        open={created === null}
        onDismiss={() => {
          // Closing because the token modal opened is not a dismissal — only
          // navigate when the user actually closes the empty form.
          if (created === null) router.back();
        }}
        onSubmit={form.handleSubmit((values) => mutation.mutate(values))}
        footer={
          <>
            <Button
              type="button"
              variant="ghost"
              onClick={() => router.back()}
            >
              Cancel
            </Button>
            <Button type="submit" disabled={mutation.isPending}>
              {submitLabel}
            </Button>
          </>
        }
      >
        <FormField
          control={form.control}
          name="email"
          label="Email"
          required
          render={({ field, id, describedBy, invalid }) => (
            <Input id={id} type="email" aria-describedby={describedBy} aria-invalid={invalid} {...field} />
          )}
        />
        <FormField
          control={form.control}
          name="full_name"
          label="Full name"
          required
          render={({ field, id, describedBy, invalid }) => (
            <Input id={id} aria-describedby={describedBy} aria-invalid={invalid} {...field} />
          )}
        />
        {withRole ? (
          <FormField
            control={form.control}
            name="is_admin"
            label="SACCO admin"
            helpText={SACCO_ADMIN_HELP}
            render={({ field, id, describedBy }) => (
              <Checkbox
                id={id}
                aria-describedby={describedBy}
                checked={field.value}
                onCheckedChange={(v) => field.onChange(Boolean(v))}
              />
            )}
          />
        ) : null}
      </FormDialog>

      <OneTimeModal
        open={created !== null}
        onAcknowledge={() => {
          setCreated(null);
          toast.success("Person added");
          router.push(listPath);
        }}
        title="Person added"
        description={codeInstructions}
        payload={created?.token ?? ""}
        payloadLabel="Password code"
        warningCopy={`Valid for ${Math.round((created?.ttlSeconds ?? 0) / 3600)} hours.`}
      />
    </>
  );
}
