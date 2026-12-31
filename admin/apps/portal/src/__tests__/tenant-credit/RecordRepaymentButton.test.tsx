// admin/apps/portal/src/__tests__/tenant-credit/RecordRepaymentButton.test.tsx
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { TenantCurrencyProvider, Toaster, toast } from "@sacco/ui";
import type { GlAccountOption } from "@/lib/gl-accounts";

const refresh = vi.fn();
vi.mock("next/navigation", () => ({ useRouter: () => ({ refresh }) }));

const recordRepayment = vi.fn();
vi.mock("@/auth/use-auth", () => ({
  useAuth: () => ({ resources: { credit: { recordRepayment } } }),
}));

import {
  RecordRepaymentButton,
} from "../../../app/(tenant-authed)/credit/loans/[id]/_components/RecordRepaymentButton";

const GL = "550e8400-e29b-41d4-a716-446655440050";
const glAccounts: GlAccountOption[] = [
  { id: GL, code: "1010", name: "Cash in Hand", usable_for: ["cash_payment"] },
  { id: "x1", code: "9999", name: "Not For This Form", usable_for: [] },
];

function renderButton() {
  const qc = new QueryClient();
  return render(
    <QueryClientProvider client={qc}>
      <TenantCurrencyProvider currency="UGX" timeZone="Africa/Kampala">
        <RecordRepaymentButton loanId="l1" owed="12500.0000" glAccounts={glAccounts} />
      </TenantCurrencyProvider>
      <Toaster />
    </QueryClientProvider>,
  );
}

describe("RecordRepaymentButton", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    toast.dismiss();
  });

  it("records a repayment", async () => {
    recordRepayment.mockResolvedValue({ data: { id: "r1" }, error: undefined });
    renderButton();
    await userEvent.click(screen.getByRole("button", { name: /record repayment/i }));
    await userEvent.type(screen.getByLabelText(/amount/i), "95000");
    await userEvent.click(screen.getByLabelText(/cash or bank account/i));
    await userEvent.click(await screen.findByRole("option", { name: /Cash in Hand/ }));
    await userEvent.click(screen.getByRole("button", { name: /post repayment/i }));

    expect(await screen.findByText(/repayment recorded/i)).toBeInTheDocument();
    expect(recordRepayment).toHaveBeenCalledWith(
      "l1",
      expect.objectContaining({ amount: "95000", payment_account_id: GL }),
    );
  });

  it("says what is owed and what a repayment pays first", async () => {
    renderButton();
    await userEvent.click(screen.getByRole("button", { name: /record repayment/i }));
    expect(screen.getByText(/Total owed today/)).toHaveTextContent(/12,500/);
    expect(screen.getByText(/interest first, then principal, then penalties/)).toBeInTheDocument();
  });

  it("gives a second repayment its own key", async () => {
    recordRepayment.mockResolvedValue({ data: { id: "r1" }, error: undefined });
    renderButton();
    for (const amount of ["1000", "2000"]) {
      await userEvent.click(screen.getByRole("button", { name: /record repayment/i }));
      await userEvent.type(screen.getByLabelText(/amount/i), amount);
      await userEvent.click(screen.getByLabelText(/cash or bank account/i));
      await userEvent.click(await screen.findByRole("option", { name: /Cash in Hand/ }));
      await userEvent.click(screen.getByRole("button", { name: /post repayment/i }));
      await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    }
    expect(recordRepayment).toHaveBeenCalledTimes(2);
    const keys = recordRepayment.mock.calls.map(
      (c) => (c[1] as { idempotency_key: string }).idempotency_key,
    );
    expect(keys[0]).toBeTruthy();
    expect(keys[1]).not.toBe(keys[0]);
  });
});
