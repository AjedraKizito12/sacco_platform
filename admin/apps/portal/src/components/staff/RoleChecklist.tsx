"use client";

import { Checkbox } from "@sacco/ui";
import type { StaffRoleOut } from "@sacco/schemas";

/** Pick any number of roles: what they allow adds up. */
export function RoleChecklist({
  roles,
  value,
  onChange,
  describedBy,
}: {
  roles: StaffRoleOut[];
  value: string[];
  onChange: (next: string[]) => void;
  describedBy?: string | undefined;
}) {
  if (roles.length === 0) {
    return <p className="text-[var(--text-secondary)]">This SACCO has no roles yet.</p>;
  }
  return (
    <div role="group" aria-label="Roles" aria-describedby={describedBy} className="flex flex-col gap-3">
      {roles.map((role) => (
        <label key={role.id} htmlFor={`role-${role.id}`} className="flex cursor-pointer items-start gap-3">
          <Checkbox
            id={`role-${role.id}`}
            checked={value.includes(role.id)}
            onCheckedChange={(on) =>
              onChange(on ? [...value, role.id] : value.filter((id) => id !== role.id))
            }
          />
          <span className="flex flex-col">
            <span className="text-sm font-medium text-[var(--text-primary)]">{role.name}</span>
            {role.description ? (
              <span className="text-[13px] text-[var(--text-secondary)]">{role.description}</span>
            ) : null}
          </span>
        </label>
      ))}
    </div>
  );
}
