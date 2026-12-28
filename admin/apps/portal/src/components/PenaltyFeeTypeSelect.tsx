"use client";

import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@sacco/ui";
import type { PenaltyFeeTypeOption } from "@/lib/loan-fee-types";

const NONE = "none";

/** Picks the fee charged as a loan penalty. Submits the fee type's code, "" for none. */
export function PenaltyFeeTypeSelect({
  id,
  feeTypes,
  value,
  onChange,
  describedBy,
  invalid,
  allowNone = true,
}: {
  id: string;
  feeTypes: PenaltyFeeTypeOption[];
  value: string | undefined;
  onChange: (value: string) => void;
  describedBy?: string | undefined;
  invalid?: boolean;
  /** Off when a saved penalty fee can't be removed (the API ignores a blank). */
  allowNone?: boolean;
}) {
  // Keep showing a saved fee type that has since been switched off.
  const savedIsMissing = !!value && !feeTypes.some((t) => t.code === value);
  return (
    <Select value={value || NONE} onValueChange={(v) => onChange(v === NONE ? "" : v)}>
      <SelectTrigger id={id} aria-describedby={describedBy} aria-invalid={invalid}>
        <SelectValue />
      </SelectTrigger>
      <SelectContent>
        {allowNone ? <SelectItem value={NONE}>No penalty fee</SelectItem> : null}
        {feeTypes.map((t) => (
          <SelectItem key={t.code} value={t.code}>
            {t.name}
          </SelectItem>
        ))}
        {savedIsMissing ? <SelectItem value={value}>{value}</SelectItem> : null}
      </SelectContent>
    </Select>
  );
}
