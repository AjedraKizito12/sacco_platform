// admin/apps/portal/src/__tests__/tenant-savings/AccountActions.test.tsx
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { TenantCurrencyProvider, Toaster, toast } from "@sacco/ui";
import type { GlAccountOption } from "@/lib/gl-accounts";

const refresh = vi.fn();
vi.mock("next/navigation", () => ({ useRouter: () => ({ refresh }) }));

const deposit = vi.fn();
const withdraw = vi.fn();
vi.mock("@/auth/use-auth", () => ({
  useAuth: () => ({ resources: { savings: { deposit, withdraw } } }),
}));

import {
  AccountActions,
} from "../../../app/(tenant-authed)/savings/accounts/[id]/_components/AccountActions";
import { signIn } from "../staff-user";

const GL_ID = "550e8400-e29b-41d4-a716-446655440099";
const glAccounts: GlAccountOption[] = [
  { id: GL_ID, code: "1020", name: "Cash in Hand", usable_for: ["cash_payment"] },
  { id: "x1", code: "9999", name: "Not For This Form", usable_for: [] },
];

function renderActions() {
  const qc = new QueryClient();
  return render(
    <QueryClientProvider client={qc}>
      <TenantCurrencyProvider currency="UGX" timeZone="Africa/Kampala">
        <AccountActions accountId="a1" glAccounts={glAccounts} />
      </TenantCurrencyProvider>
      <Toaster />
    </QueryClientProvider>,
  );
}

describe("AccountActions", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    signIn();
    toast.dismiss();
  });

  it("posts a deposit directly (no maker-checker)", async () => {
    deposit.mockResolvedValue({ data: { id: "t1" }, error: undefined });
    renderActions();
    await userEvent.click(screen.getByRole("button", { name: "Deposit" }));
    await userEvent.type(screen.getByLabelText(/amount/i), "50000");
    await userEvent.click(screen.getByLabelText(/cash or bank account/i));
    await userEvent.click(await screen.findByRole("option", { name: /Cash in Hand/ }));
    await userEvent.click(screen.getByRole("button", { name: /post deposit/i }));

    expect(await screen.findByText(/deposit posted/i)).toBeInTheDocument();
    expect(deposit).toHaveBeenCalledWith(
      "a1",
      expect.objectContaining({ amount: "50000", payment_account_id: GL_ID }),
    );
  });

  it("requires maker-checker confirmation for a withdrawal", async () => {
    withdraw.mockResolvedValue({ data: { approval_request_id: "ar1", status: "pending" }, error: undefined });
    renderActions();
    await userEvent.click(screen.getByRole("button", { name: "Withdraw" }));
    await userEvent.type(screen.getByLabelText(/amount/i), "10000");
    await userEvent.click(screen.getByLabelText(/cash or bank account/i));
    await userEvent.click(await screen.findByRole("option", { name: /Cash in Hand/ }));
    await userEvent.click(screen.getByRole("button", { name: /request withdrawal/i }));

    const confirmButton = await screen.findByRole("button", { name: /create approval request/i });
    expect(screen.getByText(/create an approval request, not execute/i)).toBeInTheDocument();
    expect(withdraw).not.toHaveBeenCalled();
    await userEvent.click(confirmButton);

    expect(await screen.findByText(/pending approval/i)).toBeInTheDocument();
    expect(withdraw).toHaveBeenCalledWith(
      "a1",
      expect.objectContaining({ amount: "10000", payment_account_id: GL_ID }),
    );
  });

  async function fillAndSubmit(kind: "Deposit" | "Withdraw", amount: string) {
    await userEvent.type(screen.getByLabelText(/amount/i), amount);
    await userEvent.click(screen.getByLabelText(/cash or bank account/i));
    await userEvent.click(await screen.findByRole("option", { name: /Cash in Hand/ }));
    if (kind === "Deposit") {
      await userEvent.click(screen.getByRole("button", { name: /post deposit/i }));
    } else {
      await userEvent.click(screen.getByRole("button", { name: /request withdrawal/i }));
      await userEvent.click(await screen.findByRole("button", { name: /create approval request/i }));
    }
  }

  const keyOf = (mock: typeof deposit, call: number) =>
    (mock.mock.calls[call]?.[1] as { idempotency_key: string }).idempotency_key;

  it.each([
    ["Deposit" as const, deposit],
    ["Withdraw" as const, withdraw],
  ])("%s: a second transaction after a success gets its own key", async (kind, mock) => {
    mock.mockResolvedValue({ data: { id: "t1" }, error: undefined });
    renderActions();
    for (const amount of ["1000", "2000"]) {
      await userEvent.click(screen.getByRole("button", { name: kind }));
      await fillAndSubmit(kind, amount);
      await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    }
    expect(mock).toHaveBeenCalledTimes(2);
    expect(keyOf(mock, 0)).toBeTruthy();
    expect(keyOf(mock, 1)).not.toBe(keyOf(mock, 0));
  });

  it("keeps the key after an unclear failure, so a retry can't post twice", async () => {
    deposit.mockRejectedValueOnce(new TypeError("Failed to fetch"));
    deposit.mockResolvedValue({ data: { id: "t1" }, error: undefined });
    renderActions();
    await userEvent.click(screen.getByRole("button", { name: "Deposit" }));
    await fillAndSubmit("Deposit", "1000");
    expect(await screen.findByText(/couldn't confirm whether this was recorded/i)).toBeInTheDocument();
    expect(screen.queryByText(/was not posted/i)).not.toBeInTheDocument();

    await userEvent.click(screen.getByRole("button", { name: /post deposit/i }));
    expect(await screen.findByText(/deposit posted/i)).toBeInTheDocument();
    expect(keyOf(deposit, 1)).toBe(keyOf(deposit, 0));
  });

  it("closes the form and renews the key when an edited retry is refused", async () => {
    deposit.mockRejectedValueOnce(new TypeError("Failed to fetch"));
    deposit.mockResolvedValueOnce({
      data: undefined,
      error: { detail: "Already recorded", code: "idempotency_conflict" },
    });
    deposit.mockResolvedValue({ data: { id: "t2" }, error: undefined });
    renderActions();
    await userEvent.click(screen.getByRole("button", { name: "Deposit" }));
    await fillAndSubmit("Deposit", "1000");
    await screen.findByText(/couldn't confirm/i);
    await userEvent.type(screen.getByLabelText(/amount/i), "5");
    await userEvent.click(screen.getByRole("button", { name: /post deposit/i }));

    expect(await screen.findByText(/earlier entry was already recorded/i)).toBeInTheDocument();
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    expect(refresh).toHaveBeenCalled();
    expect(deposit).toHaveBeenCalledTimes(2); // nothing is posted without the user

    await userEvent.click(screen.getByRole("button", { name: "Deposit" }));
    await fillAndSubmit("Deposit", "2000");
    await waitFor(() => expect(deposit).toHaveBeenCalledTimes(3));
    expect(keyOf(deposit, 1)).toBe(keyOf(deposit, 0));
    expect(keyOf(deposit, 2)).not.toBe(keyOf(deposit, 0));
  });

  it("sends one request for a double click", async () => {
    deposit.mockReturnValue(new Promise(() => {}));
    renderActions();
    await userEvent.click(screen.getByRole("button", { name: "Deposit" }));
    await fillAndSubmit("Deposit", "1000");
    await userEvent.click(screen.getByRole("button", { name: /post deposit/i }));
    expect(deposit).toHaveBeenCalledTimes(1);
  });

  it("starts with the only cash account chosen and hides accounts that don't apply", async () => {
    renderActions();
    await userEvent.click(screen.getByRole("button", { name: "Deposit" }));
    const picker = screen.getByLabelText(/cash or bank account/i);
    expect(picker).toHaveTextContent("1020 — Cash in Hand");
    await userEvent.click(picker);
    expect((await screen.findAllByRole("option")).map((o) => o.textContent)).toEqual([
      "1020 — Cash in Hand",
    ]);
  });

  it("offers only what the person's roles allow", () => {
    signIn(["savings.view", "savings.deposit"]);
    renderActions();
    expect(screen.getByRole("button", { name: "Deposit" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Withdraw" })).not.toBeInTheDocument();
  });
});
