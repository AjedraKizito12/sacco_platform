// admin/apps/portal/src/__tests__/tenant-credit/DisburseButton.test.tsx
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { Toaster, toast } from "@sacco/ui";

const push = vi.fn();
vi.mock("next/navigation", () => ({ useRouter: () => ({ push }) }));

const disburse = vi.fn();
vi.mock("@/auth/use-auth", () => ({
  useAuth: () => ({ resources: { credit: { disburse } } }),
}));

import {
  DisburseButton,
  type DisbursementAccountChoice,
} from "../../../app/(tenant-authed)/credit/applications/[id]/_components/DisburseButton";

const SAV = "550e8400-e29b-41d4-a716-446655440061";

function renderButton(accountChoice?: DisbursementAccountChoice) {
  const qc = new QueryClient();
  return render(
    <QueryClientProvider client={qc}>
      <DisburseButton
        applicationId="a1"
        {...(accountChoice ? { accountChoice } : {})}
      />
      <Toaster />
    </QueryClientProvider>,
  );
}

describe("DisburseButton", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    toast.dismiss();
  });

  it("disburses via a confirm dialog and redirects to the loan", async () => {
    disburse.mockResolvedValue({ data: { id: "l9" }, error: undefined });
    renderButton();
    await userEvent.click(screen.getByRole("button", { name: "Disburse" }));
    const confirmButtons = await screen.findAllByRole("button", { name: "Disburse" });
    await userEvent.click(confirmButtons[confirmButtons.length - 1]!);

    expect(await screen.findByText(/loan disbursed/i)).toBeInTheDocument();
    expect(disburse).toHaveBeenCalledWith(
      "a1",
      expect.objectContaining({ idempotency_key: expect.any(String) }),
    );
    expect(push).toHaveBeenCalledWith("/credit/loans/l9");
  });

  it("is disabled with the reason while the guarantors fall short", () => {
    render(
      <QueryClientProvider client={new QueryClient()}>
        <DisburseButton applicationId="a1" blockedReason="Ben has no savings account" />
      </QueryClientProvider>,
    );
    const button = screen.getByRole("button", { name: "Disburse" });
    expect(button).toBeDisabled();
    expect(button).toHaveAccessibleDescription("Ben has no savings account");
  });

  it("asks for a payout account when the application has none", async () => {
    disburse.mockResolvedValue({ data: { id: "l9" }, error: undefined });
    renderButton({
      label: "Savings account",
      options: [
        { id: SAV, label: "Ordinary Savings" },
        { id: "550e8400-e29b-41d4-a716-446655440062", label: "Holiday Savings" },
      ],
    });
    await userEvent.click(screen.getByRole("button", { name: "Disburse" }));
    await userEvent.click(screen.getByLabelText(/savings account/i));
    await userEvent.click(await screen.findByRole("option", { name: "Ordinary Savings" }));
    await userEvent.click(screen.getByRole("button", { name: /disburse loan/i }));

    expect(await screen.findByText(/loan disbursed/i)).toBeInTheDocument();
    expect(disburse).toHaveBeenCalledWith(
      "a1",
      expect.objectContaining({ disbursement_account_id: SAV }),
    );
  });

  it("pre-selects the only eligible account", async () => {
    disburse.mockResolvedValue({ data: { id: "l9" }, error: undefined });
    renderButton({ label: "Savings account", options: [{ id: SAV, label: "Ordinary Savings" }] });
    await userEvent.click(screen.getByRole("button", { name: "Disburse" }));
    await userEvent.click(screen.getByRole("button", { name: /disburse loan/i }));

    expect(await screen.findByText(/loan disbursed/i)).toBeInTheDocument();
    expect(disburse).toHaveBeenCalledWith(
      "a1",
      expect.objectContaining({ disbursement_account_id: SAV }),
    );
  });

  it("will not disburse until a payout account is chosen", async () => {
    renderButton({
      label: "Savings account",
      options: [
        { id: SAV, label: "Ordinary Savings" },
        { id: "550e8400-e29b-41d4-a716-446655440062", label: "Holiday Savings" },
      ],
    });
    await userEvent.click(screen.getByRole("button", { name: "Disburse" }));
    await userEvent.click(screen.getByRole("button", { name: /disburse loan/i }));

    expect(await screen.findByText(/choose a payout account/i)).toBeInTheDocument();
    expect(disburse).not.toHaveBeenCalled();
  });
});
