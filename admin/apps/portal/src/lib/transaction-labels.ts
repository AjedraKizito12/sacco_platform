/** Plain words for the transaction codes the API returns. An unknown code is shown as it came. */
const LABELS: Record<string, string> = {
  // Savings
  deposit: "Deposit",
  withdrawal: "Withdrawal",
  SYSTEM_DEBIT: "Fee collected",
  SYSTEM_CREDIT: "Credit",
  EXTERNAL_CREDIT: "Loan payout",
  EXTERNAL_DEBIT: "Loan repayment",
  REVERSAL_CREDIT: "Reversal",
  REVERSAL_DEBIT: "Reversal",
  // Shares
  purchase: "Purchase",
  redemption: "Redemption",
  // Loan statement
  disbursement: "Payout",
  interest_booked: "Interest charged",
  interest_accrual: "Interest charged",
  repayment: "Repayment",
  repayment_reversal: "Repayment reversed",
  penalty_assessed: "Penalty",
  penalty_payment: "Penalty paid",
  penalty_payment_reversal: "Penalty payment reversed",
  penalty_waived: "Penalty waived",
  write_off: "Write-off",
  recovery: "Write-off recovered",
  other: "Other",
};

export function transactionLabel(code: string): string {
  return LABELS[code] ?? code;
}
