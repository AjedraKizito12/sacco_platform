import { describe, expect, it } from "vitest";
import { transactionLabel } from "@/lib/transaction-labels";

describe("transactionLabel", () => {
  it("names the codes the ledger uses", () => {
    expect(transactionLabel("SYSTEM_DEBIT")).toBe("Fee collected");
    expect(transactionLabel("repayment_reversal")).toBe("Repayment reversed");
    expect(transactionLabel("penalty_waived")).toBe("Penalty waived");
    expect(transactionLabel("EXTERNAL_CREDIT")).toBe("Loan payout");
    expect(transactionLabel("EXTERNAL_DEBIT")).toBe("Loan repayment");
  });
  it("shows an unknown code as it came", () => {
    expect(transactionLabel("SOMETHING_NEW")).toBe("SOMETHING_NEW");
  });
});
