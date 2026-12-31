"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState } from "react";
import { useForm } from "react-hook-form";
import { zodResolver } from "@hookform/resolvers/zod";
import { Button, Card, Checkbox, ConfirmDialog, FormField, Input, toast } from "@sacco/ui";
import { queryKeys, useTypedMutation } from "@sacco/api-client";
import {
  staffRoleFormSchema,
  withNeeded,
  type StaffPermissionAreaOut,
  type StaffRoleFormInput,
  type StaffRoleInput,
  type StaffRoleOut,
} from "@sacco/schemas";
import { useAuth } from "@/auth/use-auth";
import { apiErrorMessage } from "@/lib/api-error";

type Result<T> = Promise<{ data?: T; error?: unknown }>;

/**
 * Creates or changes a role. `mayGive` holds what the signed-in person can put in
 * a role (undefined: anything); the API decides.
 */
export function RoleEditor({
  role,
  copyOf,
  areas,
  canEdit,
  mayGive,
}: {
  /** The role to change. Leave out to create one. */
  role?: StaffRoleOut;
  /** Start a new role from this one. */
  copyOf?: StaffRoleOut;
  areas: StaffPermissionAreaOut[];
  canEdit: boolean;
  mayGive?: string[];
}) {
  const router = useRouter();
  const { resources } = useAuth();
  const [deleting, setDeleting] = useState(false);

  const start = role ?? copyOf;
  const form = useForm<StaffRoleFormInput>({
    resolver: zodResolver(staffRoleFormSchema),
    defaultValues: {
      name: role?.name ?? (copyOf ? `${copyOf.name} (copy)` : ""),
      description: start?.description ?? "",
      permissions: start?.permissions ?? [],
    },
  });

  const save = useTypedMutation<StaffRoleOut, StaffRoleInput>(
    async (body) => {
      const res = await ((role
        ? resources.staff.patchRole(role.id, body)
        : resources.staff.createRole(body)) as Result<StaffRoleOut>);
      if (res.error) throw res.error;
      return res.data!;
    },
    {
      invalidates: [queryKeys.staff.roles()],
      onSuccess: (saved) => {
        toast.success(role ? "Role saved" : "Role created", {
          ...(role && role.holders > 0
            ? { description: "The change applies to the people who hold it straight away." }
            : {}),
        });
        if (role) {
          form.reset({
            name: saved.name,
            description: saved.description ?? "",
            permissions: saved.permissions,
          });
          router.refresh();
        } else {
          router.push("/staff/roles");
        }
      },
      onError: (error) => {
        toast.error("The role was not saved", {
          description: apiErrorMessage(error, "Please try again."),
        });
      },
    },
  );

  const remove = useTypedMutation<void, void>(
    async () => {
      const res = await (resources.staff.deleteRole(role!.id) as Result<unknown>);
      if (res.error) throw res.error;
    },
    {
      invalidates: [queryKeys.staff.roles()],
      onSuccess: () => {
        toast.success("Role deleted");
        router.push("/staff/roles");
      },
      onError: (error) => {
        setDeleting(false);
        toast.error("The role was not deleted", {
          description: apiErrorMessage(error, "Please try again."),
        });
      },
    },
  );

  /** Ticking a permission ticks what it needs; clearing one clears what needs it. */
  const toggle = (current: string[], key: string, on: boolean): string[] =>
    on
      ? withNeeded([...current, key], areas)
      : current.filter((k) => !withNeeded([k], areas).includes(key));

  return (
    <form
      noValidate
      className="flex flex-col gap-6"
      onSubmit={form.handleSubmit((v) =>
        save.mutate({ ...v, description: v.description || null }),
      )}
    >
      <fieldset disabled={!canEdit} className="contents">
        <Card className="flex max-w-xl flex-col gap-5 p-6">
          <FormField
            control={form.control}
            name="name"
            label="Name"
            required
            render={({ field, id, describedBy, invalid }) => (
              <Input id={id} aria-describedby={describedBy} aria-invalid={invalid} {...field} />
            )}
          />
          <FormField
            control={form.control}
            name="description"
            label="What this role is for"
            render={({ field, id, describedBy, invalid }) => (
              <Input id={id} aria-describedby={describedBy} aria-invalid={invalid} {...field} />
            )}
          />
        </Card>

        <FormField
          control={form.control}
          name="permissions"
          label="What people with this role can do"
          render={({ field }) => (
            <div className="grid items-start gap-4 lg:grid-cols-2">
              {areas.map((area) => {
                const offered = area.permissions.filter((p) => !p.admin_only);
                if (offered.length === 0) return null;
                return (
                  <Card key={area.key} role="group" aria-label={area.label} className="flex flex-col gap-3 p-5">
                    <h2 className="font-semibold">{area.label}</h2>
                    {offered.map((p) => (
                      <label key={p.key} htmlFor={p.key} className="flex items-start gap-3 text-sm">
                        <Checkbox
                          id={p.key}
                          checked={field.value.includes(p.key)}
                          disabled={
                            !canEdit ||
                            (mayGive !== undefined &&
                              !withNeeded([p.key], areas).every((k) => mayGive.includes(k)))
                          }
                          onCheckedChange={(on) =>
                            field.onChange(toggle(field.value, p.key, Boolean(on)))
                          }
                        />
                        {p.label}
                      </label>
                    ))}
                  </Card>
                );
              })}
            </div>
          )}
        />
      </fieldset>

      {canEdit ? (
        <div className="flex flex-wrap items-center gap-3">
          <Button type="submit" disabled={save.isPending}>
            {role ? "Save role" : "Create role"}
          </Button>
          <Button asChild type="button" variant="ghost">
            <Link href="/staff/roles">{role ? "Back to roles" : "Cancel"}</Link>
          </Button>
          {role ? (
            <>
              <Button asChild type="button" variant="secondary">
                <Link href={`/staff/roles/new?copy=${role.id}`}>Copy role</Link>
              </Button>
              <Button
                type="button"
                variant="destructive"
                disabled={role.holders > 0}
                aria-describedby={role.holders > 0 ? "role-in-use" : undefined}
                onClick={() => setDeleting(true)}
              >
                Delete role
              </Button>
              {role.holders > 0 ? (
                <span id="role-in-use" className="text-[13px] text-[var(--text-secondary)]">
                  Give the people who hold this role another one before deleting it.
                </span>
              ) : null}
            </>
          ) : null}
        </div>
      ) : null}

      <ConfirmDialog
        open={deleting}
        onOpenChange={setDeleting}
        title={`Delete ${role?.name ?? "role"}?`}
        description="Nobody holds this role. This can't be undone."
        confirmLabel="Delete role"
        destructive
        busy={remove.isPending}
        onConfirm={() => remove.mutate()}
      />
    </form>
  );
}
