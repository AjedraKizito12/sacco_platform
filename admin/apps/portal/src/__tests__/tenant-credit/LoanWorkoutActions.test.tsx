// admin/apps/portal/src/__tests__/tenant-credit/LoanWorkoutActions.test.tsx
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { TenantCurrencyProvider, Toaster, toast } from "@sacco/ui";
import type { GlAccountOption } from "@/lib/gl-accounts";

const refresh = vi.fn();
vi.mock("next/navigation", () => ({ useRouter: () => ({ refresh }) }));

const writeOff = vi.fn();
const restructure = vi.fn();
const recover = vi.fn();
vi.mock("@/auth/use-auth", () => ({
  useAuth: () => ({ resources: { credit: { writeOff, restructure, recover } } }),
}));

import {
  LoanWorkoutActions,
} from "../../../app/(tenant-authed)/credit/loans/[id]/_components/LoanWorkoutActions";
import { signIn } from "../staff-user";

const glAccounts: GlAccountOption[] = [
  { id: "g1", code: "5100", name: "Loan Loss", usable_for: ["loan_loss_expense"] },
  { id: "x1", code: "9999", name: "Not For This Form", usable_for: [] },
];

function renderActions(status: string) {
  const qc = new QueryClient();
  return render(
    <QueryClientProvider client={qc}>
      <TenantCurrencyProvider currency="UGX" timeZone="Africa/Kampala">
        <LoanWorkoutActions loanId="l1" status={status} glAccounts={glAccounts} />
      </TenantCurrencyProvider>
      <Toaster />
    </QueryClientProvider>,
  );
}

describe("LoanWorkoutActions", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    signIn();
    toast.dismiss();
  });

  it("writes off directly (direct=true)", async () => {
    writeOff.mockResolvedValue({
      data: { direct: true, approval_request_id: null, journal_entry_id: "j1" },
      error: undefined,
    });
    renderActions("disbursed");
    await userEvent.click(screen.getByRole("button", { name: /write off/i }));
    await userEvent.type(screen.getByLabelText(/amount/i), "500000");
    await userEvent.type(screen.getByLabelText(/reason/i), "Borrower deceased; collateral exhausted.");
    await userEvent.click(screen.getByRole("button", { name: /request write-off/i }));

    expect(await screen.findByText(/loan written off/i)).toBeInTheDocument();
    expect(writeOff).toHaveBeenCalledWith("l1", expect.objectContaining({ amount: "500000" }));
  });

  it("offers nothing on a loan that is fully repaid", () => {
    renderActions("closed");
    expect(screen.queryByRole("button")).not.toBeInTheDocument();
  });

  it("submits a restructure for approval", async () => {
    restructure.mockResolvedValue({ data: { approval_request_id: "ar1" }, error: undefined });
    renderActions("disbursed");
    await userEvent.click(screen.getByRole("button", { name: /restructure/i }));
    await userEvent.type(screen.getByLabelText(/periods/i), "3");
    await userEvent.type(
      screen.getByLabelText(/reason/i),
      "Borrower lost job, extending the term to ease repayment",
    );
    await userEvent.click(screen.getByRole("button", { name: /request restructuring/i }));

    expect(await screen.findByText(/pending approval/i)).toBeInTheDocument();
    expect(restructure).toHaveBeenCalledWith(
      "l1",
      expect.objectContaining({ restructuring_type: "term_extension", periods_added: "3" }),
    );
  });

  it("shows Recover only when written off", async () => {
    recover.mockResolvedValue({ data: { journal_entry_id: "j2" }, error: undefined });
    renderActions("written_off");
    expect(screen.queryByRole("button", { name: /write off/i })).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: /recover/i }));
    await userEvent.type(screen.getByLabelText(/amount/i), "100000");
    await userEvent.type(screen.getByLabelText(/reason/i), "Partial recovery from guarantor");
    await userEvent.click(screen.getByRole("button", { name: /post recovery/i }));

    expect(await screen.findByText(/recovery posted/i)).toBeInTheDocument();
    expect(recover).toHaveBeenCalledWith("l1", expect.objectContaining({ amount: "100000" }));
  });

  it.each([
    ["disbursed", "Write off", writeOff, /request write-off/i, /amount/i],
    ["disbursed", "Restructure", restructure, /request restructuring/i, /periods/i],
    ["written_off", "Recover", recover, /post recovery/i, /amount/i],
  ])("%s loan, %s: a second one gets its own key", async (status, open, mock, submit, field) => {
    mock.mockResolvedValue({ data: { direct: true }, error: undefined });
    renderActions(status);
    for (const value of ["1", "2"]) {
      await userEvent.click(screen.getByRole("button", { name: open }));
      await userEvent.type(screen.getByLabelText(field), value);
      await userEvent.type(screen.getByLabelText(/reason/i), "Agreed with the borrower at the branch");
      await userEvent.click(screen.getByRole("button", { name: submit }));
      await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    }
    expect(mock).toHaveBeenCalledTimes(2);
    const keys = mock.mock.calls.map(
      (c) => (c[1] as { idempotency_key: string }).idempotency_key,
    );
    expect(keys[0]).toBeTruthy();
    expect(keys[1]).not.toBe(keys[0]);
  });
});
