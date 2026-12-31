"use client";

import { useRouter } from "next/navigation";
import { useForm } from "react-hook-form";
import { zodResolver } from "@hookform/resolvers/zod";
import { Button, Checkbox, FormDialog, FormField, Input, toast } from "@sacco/ui";
import { useTypedMutation } from "@sacco/api-client";
import {
  tenantUserCreateSchema,
  type StaffRoleOut,
  type TenantUserCreateInput,
} from "@sacco/schemas";
import { apiErrorMessage } from "@/lib/api-error";
import { passwordEmailMessage, ROLES_HELP, SACCO_ADMIN_HELP, type PasswordEmail } from "./copy";
import { RoleChecklist } from "./RoleChecklist";

/** Adds a person who can sign in, and emails them a link to choose a password. */
export function CreateStaffDialog({
  title,
  description,
  submitLabel,
  withRole,
  roles,
  create,
  invalidates,
  listPath,
}: {
  title: string;
  description: string;
  submitLabel: string;
  /** Offer to make the person an admin. */
  withRole: boolean;
  /** Roles to choose from. Left out: no choice is offered. */
  roles?: StaffRoleOut[];
  create: (vars: TenantUserCreateInput) => Promise<{ data?: PasswordEmail; error?: unknown }>;
  invalidates: (readonly unknown[])[];
  listPath: string;
}) {
  const router = useRouter();

  const form = useForm<TenantUserCreateInput>({
    resolver: zodResolver(tenantUserCreateSchema),
    defaultValues: { email: "", full_name: "", is_admin: false, ...(roles ? { role_ids: [] } : {}) },
  });

  const mutation = useTypedMutation<PasswordEmail, TenantUserCreateInput>(
    async (vars) => {
      const res = await create(vars);
      if (res.error) throw res.error;
      return res.data!;
    },
    {
      invalidates,
      onSuccess: (data, { email }) => {
        const notify = data.password_email_on ? toast.success : toast.warning;
        notify("Person added", { description: passwordEmailMessage(email, data) });
        router.push(listPath);
      },
      onError: (error) => {
        toast.error("The person was not added", {
          description: apiErrorMessage(error, "Please try again."),
        });
      },
    },
  );

  return (
    <FormDialog
      title={title}
      description={description}
      className="max-w-lg"
      onDismiss={() => router.back()}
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
      {roles ? (
        <FormField
          control={form.control}
          name="role_ids"
          label="Roles"
          helpText={ROLES_HELP}
          render={({ field, describedBy }) => (
            <RoleChecklist
              roles={roles}
              value={field.value ?? []}
              onChange={field.onChange}
              describedBy={describedBy}
            />
          )}
        />
      ) : null}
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
  );
}
