// admin/apps/portal/src/__tests__/tenant-credit/RequestPayoutButton.test.tsx
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { Toaster, toast } from "@sacco/ui";

const refresh = vi.fn();
vi.mock("next/navigation", () => ({ useRouter: () => ({ refresh }) }));

const disburse = vi.fn();
vi.mock("@/auth/use-auth", () => ({
  useAuth: () => ({ resources: { credit: { disburse } } }),
}));

import {
  RequestPayoutButton,
  type DisbursementAccountChoice,
} from "../../../app/(tenant-authed)/credit/applications/[id]/_components/RequestPayoutButton";

const SAV = "550e8400-e29b-41d4-a716-446655440061";

function renderButton(accountChoice?: DisbursementAccountChoice) {
  const qc = new QueryClient();
  return render(
    <QueryClientProvider client={qc}>
      <RequestPayoutButton
        applicationId="a1"
        {...(accountChoice ? { accountChoice } : {})}
      />
      <Toaster />
    </QueryClientProvider>,
  );
}

describe("RequestPayoutButton", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    toast.dismiss();
  });

  it("asks for approval instead of paying out", async () => {
    disburse.mockResolvedValue({ data: { approval_request_id: "r1" }, error: undefined });
    renderButton();
    await userEvent.click(screen.getByRole("button", { name: "Request payout" }));
    expect(disburse).not.toHaveBeenCalled();
    await userEvent.click(await screen.findByRole("button", { name: "Create Approval Request" }));

    expect(await screen.findByText(/payout requested/i)).toBeInTheDocument();
    expect(disburse).toHaveBeenCalledWith(
      "a1",
      expect.objectContaining({ idempotency_key: expect.any(String) }),
    );
    expect(refresh).toHaveBeenCalled();
  });

  it("is disabled with the reason while the guarantors fall short", () => {
    render(
      <QueryClientProvider client={new QueryClient()}>
        <RequestPayoutButton applicationId="a1" blockedReason="Ben has no savings account" />
      </QueryClientProvider>,
    );
    const button = screen.getByRole("button", { name: "Request payout" });
    expect(button).toBeDisabled();
    expect(button).toHaveAccessibleDescription("Ben has no savings account");
  });

  it("asks for a payout account when the application has none", async () => {
    disburse.mockResolvedValue({ data: { approval_request_id: "r1" }, error: undefined });
    renderButton({
      label: "Savings account",
      options: [
        { id: SAV, label: "Ordinary Savings" },
        { id: "550e8400-e29b-41d4-a716-446655440062", label: "Holiday Savings" },
      ],
    });
    await userEvent.click(screen.getByRole("button", { name: "Request payout" }));
    await userEvent.click(screen.getByLabelText(/savings account/i));
    await userEvent.click(await screen.findByRole("option", { name: "Ordinary Savings" }));
    await userEvent.click(screen.getByRole("button", { name: "Continue" }));
    await userEvent.click(await screen.findByRole("button", { name: "Create Approval Request" }));

    expect(await screen.findByText(/payout requested/i)).toBeInTheDocument();
    expect(disburse).toHaveBeenCalledWith(
      "a1",
      expect.objectContaining({ disbursement_account_id: SAV }),
    );
  });

  it("pre-selects the only eligible account", async () => {
    disburse.mockResolvedValue({ data: { approval_request_id: "r1" }, error: undefined });
    renderButton({ label: "Savings account", options: [{ id: SAV, label: "Ordinary Savings" }] });
    await userEvent.click(screen.getByRole("button", { name: "Request payout" }));
    await userEvent.click(screen.getByRole("button", { name: "Continue" }));
    await userEvent.click(await screen.findByRole("button", { name: "Create Approval Request" }));

    expect(await screen.findByText(/payout requested/i)).toBeInTheDocument();
    expect(disburse).toHaveBeenCalledWith(
      "a1",
      expect.objectContaining({ disbursement_account_id: SAV }),
    );
  });

  it("will not go on until a payout account is chosen", async () => {
    renderButton({
      label: "Savings account",
      options: [
        { id: SAV, label: "Ordinary Savings" },
        { id: "550e8400-e29b-41d4-a716-446655440062", label: "Holiday Savings" },
      ],
    });
    await userEvent.click(screen.getByRole("button", { name: "Request payout" }));
    await userEvent.click(screen.getByRole("button", { name: "Continue" }));

    expect(await screen.findByText(/choose a payout account/i)).toBeInTheDocument();
    expect(disburse).not.toHaveBeenCalled();
  });
});
