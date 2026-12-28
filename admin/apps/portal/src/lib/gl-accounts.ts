import type { AccountOut, AccountUse } from "@sacco/schemas";

export type GlAccountOption = Pick<AccountOut, "id" | "code" | "name" | "usable_for">;

/** The accounts the API accepts for this use. The rule lives in the API. */
export function accountsFor(accounts: GlAccountOption[], use: AccountUse): GlAccountOption[] {
  return accounts.filter((a) => a.usable_for.includes(use));
}

/** The only account that applies, so the form can start with it chosen. */
export function onlyAccountFor(
  accounts: GlAccountOption[],
  use: AccountUse,
): GlAccountOption | undefined {
  const matches = accountsFor(accounts, use);
  return matches.length === 1 ? matches[0] : undefined;
}
