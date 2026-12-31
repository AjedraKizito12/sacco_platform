// admin/packages/schemas/src/ledger.ts
import { z } from "zod";
import { idempotencyKey, moneyString, uuid } from "./common";

export const accountTypeSchema = z.enum([
  "asset",
  "liability",
  "equity",
  "income",
  "expense",
]);

// What an account is for. Mirrors app/modules/ledger/account_rules.py: a new
// purpose is one row there and one row here. The rule for which form accepts
// which purpose is NOT mirrored; the API sends it as AccountOut.usable_for.
export const ACCOUNT_PURPOSES = [
  { value: "cash", label: "Cash or bank", types: ["asset"] },
  { value: "loan_receivable", label: "Loans to members", types: ["asset"] },
  { value: "interest_receivable", label: "Loan interest receivable", types: ["asset"] },
  { value: "fee_receivable", label: "Fees receivable", types: ["asset"] },
  { value: "payroll_clearing", label: "Payroll deductions clearing", types: ["asset", "liability"] },
  { value: "member_savings", label: "Member savings", types: ["liability"] },
  { value: "share_capital", label: "Share capital", types: ["equity"] },
  { value: "loan_interest_income", label: "Loan interest income", types: ["income"] },
  { value: "fee_income", label: "Fee income", types: ["income"] },
  { value: "loan_loss_expense", label: "Loan losses", types: ["expense"] },
  {
    value: "general",
    label: "Other",
    types: ["asset", "liability", "equity", "income", "expense"],
  },
] as const;

export function accountPurposesFor(accountType: string) {
  return ACCOUNT_PURPOSES.filter((p) => (p.types as readonly string[]).includes(accountType));
}

export function accountPurposeLabel(purpose: string | null): string {
  if (purpose === null) return "Not set";
  return ACCOUNT_PURPOSES.find((p) => p.value === purpose)?.label ?? purpose;
}

// Where a form asks for an account. Mirrors AccountUse in account_rules.py.
export type AccountUse =
  | "cash_payment"
  | "payroll_clearing"
  | "loan_payout_internal"
  | "fee_journal_voucher"
  | "savings_liability"
  | "share_capital"
  | "loan_principal_receivable"
  | "loan_interest_receivable"
  | "loan_interest_income"
  | "loan_loss_expense"
  | "fee_income"
  | "fee_receivable";

// No code: the API assigns it.
export const accountSchema = z.object({
  name: z.string().trim().min(1).max(200),
  account_type: accountTypeSchema,
  // One of ACCOUNT_PURPOSES; "" while nothing is chosen yet.
  purpose: z.string().min(1, "Choose what the account is used for"),
  parent_id: uuid.optional(),
  description: z.string().trim().max(1000).optional().or(z.literal("")),
});

// Manual GL entry — debits MUST equal credits.
export const journalLineSchema = z.object({
  account_id: uuid,
  debit_amount: moneyString({ min: "0" }).default("0"),
  credit_amount: moneyString({ min: "0" }).default("0"),
  description: z.string().trim().max(500).optional().or(z.literal("")),
});

export const manualJournalEntrySchema = z
  .object({
    // No reference: the API assigns the journal number.
    description: z.string().trim().min(1).max(500),
    lines: z.array(journalLineSchema).min(2, "Need at least two lines"),
    idempotency_key: idempotencyKey,
  })
  .refine(
    (data) => {
      const totalDebit = data.lines.reduce(
        (s, l) => s + Number.parseFloat(l.debit_amount),
        0,
      );
      const totalCredit = data.lines.reduce(
        (s, l) => s + Number.parseFloat(l.credit_amount),
        0,
      );
      return Math.abs(totalDebit - totalCredit) < 0.0001;
    },
    { message: "Debits must equal credits", path: ["lines"] },
  )
  .refine(
    (data) =>
      data.lines.every(
        (l) =>
          (Number.parseFloat(l.debit_amount) > 0) !==
          (Number.parseFloat(l.credit_amount) > 0),
      ),
    {
      message: "Each line must be either a debit OR a credit, not both",
      path: ["lines"],
    },
  );

export type AccountInput = z.infer<typeof accountSchema>;
export type ManualJournalEntryInput = z.infer<typeof manualJournalEntrySchema>;
export type AccountType = z.infer<typeof accountTypeSchema>;

// Mirror app/modules/ledger/schemas.py. Decimals are JSON strings.
export interface AccountOut {
  id: string;
  code: string;
  name: string;
  account_type: string;
  purpose: string | null;
  usable_for: AccountUse[];
  parent_id: string | null;
  is_active: boolean;
  description: string | null;
  created_at: string;
  updated_at: string;
}

export interface AccountWithBalanceOut extends AccountOut {
  balance: string;
}

export interface JournalLineOut {
  id: string;
  account_id: string;
  debit_amount: string;
  credit_amount: string;
  description: string | null;
}

export interface JournalEntryOut {
  id: string;
  reference: string;
  description: string;
  posted_by: string;
  posted_at: string;
  idempotency_key: string;
  /** The entry this one takes back, and why. */
  reversal_of_id?: string | null;
  reversal_reason?: string | null;
  /** The entry that took this one back. */
  reversed_by_id?: string | null;
  lines: JournalLineOut[];
}

export interface ManualGLSubmitOut {
  approval_request_id: string;
  reference: string;
  status: string;
}
