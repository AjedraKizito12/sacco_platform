"use client";

import { useForm } from "react-hook-form";
import { zodResolver } from "@hookform/resolvers/zod";
import { Button, Card, Checkbox, FormField, Input, toast } from "@sacco/ui";
import { useTypedMutation } from "@sacco/api-client";
import {
  tenantUserPatchSchema,
  type TenantUserOut,
  type TenantUserPatchInput,
} from "@sacco/schemas";
import { apiErrorMessage } from "@/lib/api-error";
import { SACCO_ADMIN_HELP } from "./copy";

export function EditStaffForm({
  user,
  withRole,
  save,
  invalidates,
  onSaved,
  onCancel,
}: {
  user: TenantUserOut;
  /** Offer to make the person an admin, or end it. */
  withRole: boolean;
  save: (vars: TenantUserPatchInput) => Promise<{ data?: unknown; error?: unknown }>;
  invalidates: (readonly unknown[])[];
  onSaved: () => void;
  onCancel?: () => void;
}) {

  const form = useForm<TenantUserPatchInput>({
    resolver: zodResolver(tenantUserPatchSchema),
    defaultValues: {
      full_name: user.full_name,
      is_active: user.is_active,
      is_admin: user.is_admin,
    },
  });

  // A direct operation (no maker-checker).
  const mutation = useTypedMutation<unknown, TenantUserPatchInput>(
    async (vars) => {
      const res = await save(vars);
      if (res.error) throw res.error;
      return res.data;
    },
    {
      invalidates,
      onSuccess: () => {
        toast.success("Changes saved");
        onSaved();
      },
      onError: (error) => {
        toast.error("The changes were not saved", {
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
        name="full_name"
        label="Full name"
        required
        render={({ field, id, describedBy, invalid }) => (
          <Input
            id={id}
            aria-describedby={describedBy}
            aria-invalid={invalid}
            value={field.value ?? ""}
            onChange={field.onChange}
            onBlur={field.onBlur}
            name={field.name}
            ref={field.ref}
          />
        )}
      />
      <FormField
        control={form.control}
        name="is_active"
        label="Active"
        helpText="An inactive person can't sign in. Turning this off signs them out."
        render={({ field, id, describedBy }) => (
          <Checkbox
            id={id}
            aria-describedby={describedBy}
            checked={field.value ?? false}
            onCheckedChange={(v) => field.onChange(Boolean(v))}
          />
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
              checked={field.value ?? false}
              onCheckedChange={(v) => field.onChange(Boolean(v))}
            />
          )}
        />
      ) : null}
      <div className="flex gap-3">
        <Button type="submit" disabled={mutation.isPending}>Save changes</Button>
        {onCancel ? (
          <Button type="button" variant="ghost" onClick={onCancel}>
            Cancel
          </Button>
        ) : null}
      </div>
    </form>
    </Card>
  );
}
