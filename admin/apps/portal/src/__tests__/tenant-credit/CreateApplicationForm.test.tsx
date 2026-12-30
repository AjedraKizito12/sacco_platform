// admin/apps/portal/src/__tests__/tenant-credit/CreateApplicationForm.test.tsx
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { TenantCurrencyProvider, Toaster, toast } from "@sacco/ui";
import type { GlAccountOption } from "@/lib/gl-accounts";

const push = vi.fn();
vi.mock("next/navigation", () => ({ useRouter: () => ({ push }) }));

const createApplication = vi.fn();
vi.mock("@/auth/use-auth", () => ({
  useAuth: () => ({ resources: { credit: { createApplication } } }),
}));

import {
  CreateApplicationForm,
  type MemberOption,
  type ProductOption,
} from "../../../app/(tenant-authed)/credit/applications/new/_components/CreateApplicationForm";

const MEMBER = "550e8400-e29b-41d4-a716-446655440001";
const PRODUCT = "550e8400-e29b-41d4-a716-446655440003";
const SAVINGS_ONLY = "550e8400-e29b-41d4-a716-446655440004";
const GL = "550e8400-e29b-41d4-a716-446655440050";
const members: MemberOption[] = [
  { id: MEMBER, full_name: "Ada Loan", member_number: "M-0001" },
];
const products: ProductOption[] = [
  { id: PRODUCT, name: "Personal Loan", disbursement_destinations: ["member_savings", "cash"] },
  { id: SAVINGS_ONLY, name: "Savings Loan", disbursement_destinations: ["member_savings"] },
];
const glAccounts: GlAccountOption[] = [
  { id: GL, code: "1010", name: "Cash in Hand", usable_for: ["cash_payment"] },
  { id: "x1", code: "9999", name: "Not For This Form", usable_for: [] },
];

function renderForm() {
  const qc = new QueryClient();
  return render(
    <QueryClientProvider client={qc}>
      <TenantCurrencyProvider currency="UGX" timeZone="Africa/Kampala">
        <CreateApplicationForm members={members} products={products} glAccounts={glAccounts} />
      </TenantCurrencyProvider>
      <Toaster />
    </QueryClientProvider>,
  );
}

describe("CreateApplicationForm", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    toast.dismiss();
  });

  it("blocks submit when required fields are empty", async () => {
    renderForm();
    await userEvent.click(screen.getByRole("button", { name: /submit application/i }));
    expect(createApplication).not.toHaveBeenCalled();
  });

  it("submits an application and redirects to its detail", async () => {
    createApplication.mockResolvedValue({ data: { id: "a9" }, error: undefined });
    renderForm();
    await userEvent.click(screen.getByLabelText(/product/i));
    await userEvent.click(await screen.findByRole("option", { name: "Personal Loan" }));
    await userEvent.click(screen.getByLabelText(/member/i));
    await userEvent.click(await screen.findByRole("option", { name: /Ada Loan/ }));
    await userEvent.type(screen.getByLabelText(/requested amount/i), "1000000");
    await userEvent.type(screen.getByLabelText(/term/i), "12");
    await userEvent.type(screen.getByLabelText(/purpose/i), "Working capital for the shop");
    await userEvent.click(screen.getByLabelText(/disbursement account/i));
    await userEvent.click(await screen.findByRole("option", { name: /Cash in Hand/ }));
    await userEvent.click(screen.getByRole("button", { name: /submit application/i }));

    expect(await screen.findByText(/application submitted/i)).toBeInTheDocument();
    expect(createApplication).toHaveBeenCalledWith(
      expect.objectContaining({
        loan_product_id: PRODUCT,
        member_id: MEMBER,
        requested_amount: "1000000",
        requested_term_periods: "12",
        disbursement_destination: "cash",
        disbursement_account_id: GL,
      }),
    );
    expect(push).toHaveBeenCalledWith("/credit/applications/a9");
  });

  it("pays into savings when that is all the product allows, with no account to pick", async () => {
    createApplication.mockResolvedValue({ data: { id: "a10" }, error: undefined });
    renderForm();
    await userEvent.click(screen.getByLabelText(/product/i));
    await userEvent.click(await screen.findByRole("option", { name: "Savings Loan" }));
    expect(screen.queryByLabelText(/disbursement account/i)).not.toBeInTheDocument();
    await userEvent.click(screen.getByLabelText(/disbursement destination/i));
    expect(screen.getAllByRole("option").map((o) => o.textContent)).toEqual(["Member savings"]);
    await userEvent.keyboard("{Escape}");
    await userEvent.click(screen.getByLabelText(/^member/i));
    await userEvent.click(await screen.findByRole("option", { name: /Ada Loan/ }));
    await userEvent.type(screen.getByLabelText(/requested amount/i), "1000000");
    await userEvent.type(screen.getByLabelText(/term/i), "12");
    await userEvent.type(screen.getByLabelText(/purpose/i), "Working capital for the shop");
    await userEvent.click(screen.getByRole("button", { name: /submit application/i }));
    expect(await screen.findByText(/application submitted/i)).toBeInTheDocument();
    const sent = createApplication.mock.calls[0]?.[0];
    expect(sent.disbursement_destination).toBe("member_savings");
    expect(sent.disbursement_account_id).toBeUndefined();
  });
});
