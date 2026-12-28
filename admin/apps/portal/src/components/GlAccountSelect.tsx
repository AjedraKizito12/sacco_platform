"use client";

import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@sacco/ui";
import type { AccountUse } from "@sacco/schemas";
import { accountsFor, type GlAccountOption } from "@/lib/gl-accounts";

export interface GlAccountSelectProps {
  id: string;
  accounts: GlAccountOption[];
  use: AccountUse;
  value: string | undefined;
  onChange: (value: string) => void;
  describedBy?: string | undefined;
  invalid?: boolean;
  /** Which field the form submits: the account's id (default) or its code. */
  valueKey?: "id" | "code";
  placeholder?: string;
}

/** Ledger-account picker that lists only the accounts that apply to `use`. */
export function GlAccountSelect({
  id,
  accounts,
  use,
  value,
  onChange,
  describedBy,
  invalid,
  valueKey = "id",
  placeholder = "Choose a ledger account…",
}: GlAccountSelectProps) {
  const options = accountsFor(accounts, use);
  return (
    <>
      {/* When `use` changes, the browser's hidden select reports "" because the old
          choice is gone. Ignore that: it would undo the form's new default. */}
      <Select
        key={use}
        value={value ?? ""}
        onValueChange={(v) => {
          if (v) onChange(v);
        }}
        disabled={options.length === 0}
      >
        <SelectTrigger id={id} aria-describedby={describedBy} aria-invalid={invalid}>
          <SelectValue placeholder={options.length === 0 ? "No account applies" : placeholder} />
        </SelectTrigger>
        <SelectContent>
          {options.map((a) => (
            <SelectItem key={a.id} value={a[valueKey]}>
              {a.code} — {a.name}
            </SelectItem>
          ))}
        </SelectContent>
      </Select>
      {options.length === 0 ? (
        <p className="text-[var(--text-sm)] text-[var(--text-secondary)]">
          No ledger account is set up for this yet. Add one under Ledger → Accounts.
        </p>
      ) : null}
    </>
  );
}
