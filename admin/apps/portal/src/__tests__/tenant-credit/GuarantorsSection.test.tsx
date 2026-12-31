// admin/apps/portal/src/__tests__/tenant-credit/GuarantorsSection.test.tsx
import { fireEvent, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { TenantCurrencyProvider, Toaster, toast } from "@sacco/ui";
import type { GuarantorCheckOut, GuarantorDetailOut } from "@sacco/schemas";

const refresh = vi.fn();
vi.mock("next/navigation", () => ({ useRouter: () => ({ refresh }) }));

const addGuarantor = vi.fn();
const acceptGuarantor = vi.fn();
const declineGuarantor = vi.fn();
vi.mock("@/auth/use-auth", () => ({
  useAuth: () => ({
    resources: { credit: { addGuarantor, acceptGuarantor, declineGuarantor } },
  }),
}));

import {
  GuarantorsSection,
  type MemberOption,
} from "../../../app/(tenant-authed)/credit/applications/[id]/_components/GuarantorsSection";

const M2 = "550e8400-e29b-41d4-a716-446655440002";
const M3 = "550e8400-e29b-41d4-a716-446655440003";
const M4 = "550e8400-e29b-41d4-a716-446655440004";
const ben: GuarantorDetailOut = {
  id: "g1",
  loan_application_id: "a1",
  guarantor_member_id: M2,
  guaranteed_amount: "500000.00",
  status: "nominated",
  consented_at: null,
  name: "Ben Okello",
  member_number: "M-0002",
  covered: true,
  problem: null,
};
const waiting: GuarantorCheckOut = {
  required: 1,
  open_places: 0,
  reason: "Ben Okello has not accepted yet",
  guarantors: [ben],
};
const members: MemberOption[] = [
  { id: M2, full_name: "Ben Okello", member_number: "M-0002" },
  { id: M3, full_name: "Cara N", member_number: "M-0003" },
  { id: M4, full_name: "Dan P", member_number: "M-0004" },
];

function renderSection(check: GuarantorCheckOut | undefined = waiting, canEdit = true) {
  const qc = new QueryClient();
  return render(
    <QueryClientProvider client={qc}>
      <TenantCurrencyProvider currency="UGX" timeZone="Africa/Kampala">
        <GuarantorsSection applicationId="a1" check={check} members={members} canEdit={canEdit} />
      </TenantCurrencyProvider>
      <Toaster />
    </QueryClientProvider>,
  );
}

describe("GuarantorsSection", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    toast.dismiss();
  });

  it("renders a guarantor row with member label and status", () => {
    renderSection();
    expect(screen.getByText("Ben Okello (M-0002)")).toBeInTheDocument();
    expect(screen.getByText("Awaiting consent")).toBeInTheDocument();
    expect(screen.getByText(/savings cover this pledge/i)).toBeInTheDocument();
    expect(screen.getByText(/needs 1 guarantor\./i)).toBeInTheDocument();
    // Every place is taken, so there is nobody to add.
    expect(screen.queryByRole("button", { name: /add|replace/i })).not.toBeInTheDocument();
  });

  it("shows what is wrong with a guarantor instead of saying they are covered", () => {
    const problem = "Ben Okello has 1,000.00 free in savings and must cover 500,000.00";
    renderSection({ ...waiting, guarantors: [{ ...ben, covered: false, problem }] });
    expect(screen.getByText(problem)).toBeInTheDocument();
    expect(screen.queryByText(/savings cover this pledge/i)).not.toBeInTheDocument();
  });

  it("offers no changes once the application is decided", () => {
    renderSection({ ...waiting, open_places: 1 }, false);
    expect(screen.getByText("Ben Okello (M-0002)")).toBeInTheDocument();
    expect(screen.queryByRole("button")).not.toBeInTheDocument();
  });

  it("shows nothing for a product that needs no guarantors", () => {
    renderSection({ required: 0, open_places: 0, reason: null, guarantors: [] });
    expect(screen.queryByText("Guarantors")).not.toBeInTheDocument();
  });

  it("accepts a guarantor with its member id", async () => {
    acceptGuarantor.mockResolvedValue({ data: { id: "g1" }, error: undefined });
    renderSection();
    await userEvent.click(screen.getByRole("button", { name: "Accept" }));
    const confirm = await screen.findAllByRole("button", { name: "Accept" });
    await userEvent.click(confirm[confirm.length - 1]!);
    expect(await screen.findByText(/guarantor accepted/i)).toBeInTheDocument();
    expect(acceptGuarantor).toHaveBeenCalledWith("g1", { guarantor_member_id: M2 });
  });

  it("replaces a declined guarantor with exactly one other member", async () => {
    addGuarantor.mockResolvedValue({ data: [{ id: "g2" }], error: undefined });
    renderSection({
      ...waiting,
      open_places: 1,
      guarantors: [{ ...ben, status: "declined", covered: null }],
    });
    await userEvent.click(screen.getByRole("button", { name: "Replace guarantor" }));
    // The declined member stays on record and can't be chosen again.
    expect(screen.getByText("Ben Okello (M-0002)")).toBeInTheDocument();
    expect(screen.queryByText("M-0002")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: /add selected/i })).toBeDisabled();
    fireEvent.click(screen.getByRole("checkbox", { name: /Cara N/ }));
    // One place: choosing Dan moves the choice.
    fireEvent.click(screen.getByRole("checkbox", { name: /Dan P/ }));
    expect(screen.getByRole("checkbox", { name: /Cara N/ })).not.toBeChecked();
    await userEvent.click(screen.getByRole("button", { name: /add selected/i }));
    expect(await screen.findByText(/guarantors added/i)).toBeInTheDocument();
    expect(addGuarantor).toHaveBeenCalledWith("a1", { guarantor_member_ids: [M4] });
  });

  it("needs every open place filled at once", async () => {
    renderSection({ required: 2, open_places: 2, reason: "x", guarantors: [] });
    await userEvent.click(screen.getByRole("button", { name: "Add guarantors" }));
    fireEvent.click(screen.getByRole("checkbox", { name: /Cara N/ }));
    expect(screen.getByRole("button", { name: /add selected/i })).toBeDisabled();
    fireEvent.click(screen.getByRole("checkbox", { name: /Dan P/ }));
    expect(screen.getByRole("button", { name: /add selected/i })).toBeEnabled();
    expect(screen.getByRole("checkbox", { name: /Ben Okello/ })).toBeDisabled();
  });
});
