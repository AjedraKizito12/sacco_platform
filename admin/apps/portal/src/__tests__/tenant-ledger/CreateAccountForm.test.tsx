// admin/apps/portal/src/__tests__/tenant-ledger/CreateAccountForm.test.tsx
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { TenantCurrencyProvider, Toaster, toast } from "@sacco/ui";

const push = vi.fn();
vi.mock("next/navigation", () => ({ useRouter: () => ({ push }) }));

const createAccount = vi.fn();
vi.mock("@/auth/use-auth", () => ({
  useAuth: () => ({ resources: { ledger: { createAccount } } }),
}));

import {
  CreateAccountForm,
  type AccountOption,
} from "../../../app/(tenant-authed)/ledger/accounts/new/_components/CreateAccountForm";

const parents: AccountOption[] = [
  { id: "p1", code: "1000", name: "Assets", account_type: "asset" },
  { id: "p2", code: "2000", name: "Liabilities", account_type: "liability" },
];

function renderForm() {
  const qc = new QueryClient();
  return render(
    <QueryClientProvider client={qc}>
      <TenantCurrencyProvider currency="UGX" timeZone="Africa/Kampala">
        <CreateAccountForm parents={parents} />
      </TenantCurrencyProvider>
      <Toaster />
    </QueryClientProvider>,
  );
}

describe("CreateAccountForm", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    toast.dismiss();
  });

  it("blocks submit until a name and a use are given", async () => {
    renderForm();
    await userEvent.click(screen.getByRole("button", { name: /create account/i }));
    expect(createAccount).not.toHaveBeenCalled();
  });

  it("creates an account and redirects", async () => {
    createAccount.mockResolvedValue({ data: { id: "a9", code: "1400" }, error: undefined });
    renderForm();
    expect(screen.queryByLabelText(/^code/i)).not.toBeInTheDocument();
    await userEvent.type(screen.getByLabelText(/^name/i), "Cash");
    await userEvent.click(screen.getByLabelText(/used for/i));
    await userEvent.click(await screen.findByRole("option", { name: "Cash or bank" }));
    await userEvent.click(screen.getByRole("button", { name: /create account/i }));

    expect(await screen.findByText(/account 1400 created/i)).toBeInTheDocument();
    const call = createAccount.mock.calls[0]![0];
    expect(call).toMatchObject({ name: "Cash", account_type: "asset", purpose: "cash" });
    expect(call).not.toHaveProperty("code");
    expect(call).not.toHaveProperty("parent_id");
    expect(call).not.toHaveProperty("description");
    expect(push).toHaveBeenCalledWith("/ledger/accounts");
  });

  it("offers only uses and parents that fit the account type", async () => {
    renderForm();
    await userEvent.click(screen.getByLabelText(/account type/i));
    await userEvent.click(await screen.findByRole("option", { name: "Liability" }));

    await userEvent.click(screen.getByLabelText(/used for/i));
    expect((await screen.findAllByRole("option")).map((o) => o.textContent)).toEqual([
      "Payroll deductions clearing",
      "Member savings",
      "Other",
    ]);
    await userEvent.click(screen.getByRole("option", { name: "Member savings" }));

    await userEvent.click(screen.getByLabelText(/parent account/i));
    expect((await screen.findAllByRole("option")).map((o) => o.textContent)).toEqual([
      "None",
      "2000 — Liabilities",
    ]);
  });
});
