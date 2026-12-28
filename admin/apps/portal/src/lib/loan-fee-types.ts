import type { FeeTypeOut } from "@sacco/schemas";

export type PenaltyFeeTypeOption = Pick<FeeTypeOut, "code" | "name">;

/** Fee types a loan product can use for its penalty: only those charged on loans. */
export function loanFeeTypes(types: FeeTypeOut[]): PenaltyFeeTypeOption[] {
  return types
    .filter((t) => t.applicable_to === "loan")
    .map((t) => ({ code: t.code, name: t.name }));
}
