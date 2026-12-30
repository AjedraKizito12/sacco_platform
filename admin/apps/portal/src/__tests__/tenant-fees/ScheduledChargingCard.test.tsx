// admin/apps/portal/src/__tests__/tenant-fees/ScheduledChargingCard.test.tsx
import type { ComponentProps } from "react";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { TenantCurrencyProvider, Toaster, toast } from "@sacco/ui";
import type { FeeChargingPreviewOut, FeeTypeOut } from "@sacco/schemas";

const refresh = vi.fn();
vi.mock("next/navigation", () => ({ useRouter: () => ({ refresh }) }));

const previewCharging = vi.fn();
const confirmCharging = vi.fn();
vi.mock("@/auth/use-auth", () => ({
  useAuth: () => ({ resources: { fees: { previewCharging, confirmCharging } } }),
}));

import { ScheduledChargingCard } from "../../../app/(tenant-authed)/fees/types/[id]/_components/ScheduledChargingCard";

const fee: FeeTypeOut = {
  id: "f1", code: "ANNUAL_SUB", name: "Annual subscription", description: null,
  applicable_to: "member", amount_kind: "fixed", amount: "50000.0000", percentage_basis: null,
  percentage_rate: null, currency: "UGX", trigger_kind: "schedule", event_name: null,
  schedule_config: { month: 1, day: 1 }, charging_starts_on: null,
  charging_status: "not_confirmed", gl_income_account_code: "4200",
  gl_receivable_account_code: "1200", is_active: true, requires_collection: true,
};

const preview: FeeChargingPreviewOut = {
  first_charge_on: "2027-01-01", period_start: "2027-01-01", period_end: "2028-01-01",
  next_charge_on: "2028-01-01", next_charge_soon: false,
  active_members: 12, members_to_charge: 9, amount_each: "50000.0000", total: "450000.0000",
  currency: "UGX",
};

function renderCard(
  over: Partial<FeeTypeOut> = {},
  props: Partial<ComponentProps<typeof ScheduledChargingCard>> = {},
) {
  return render(
    <QueryClientProvider client={new QueryClient()}>
      <TenantCurrencyProvider currency="UGX" timeZone="Africa/Kampala">
        <ScheduledChargingCard
          feeType={{ ...fee, ...over }}
          canConfirm
          preview={preview}
          previewError={null}
          {...props}
        />
      </TenantCurrencyProvider>
      <Toaster />
    </QueryClientProvider>,
  );
}

describe("ScheduledChargingCard", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    toast.dismiss();
  });

  it("says the fee is not charging yet and shows the figures", () => {
    renderCard();
    expect(screen.getByText("Not charging yet")).toBeInTheDocument();
    expect(screen.getByText(/nobody is being charged/i)).toBeInTheDocument();
    expect(screen.getByText("12")).toBeInTheDocument();
    expect(screen.getByText("9")).toBeInTheDocument();
    expect(screen.getByText(/450,000/)).toBeInTheDocument();
  });

  it("confirms the previewed date only after the dialog", async () => {
    confirmCharging.mockResolvedValue({ data: fee, error: undefined });
    renderCard();
    await userEvent.click(screen.getByRole("button", { name: "Confirm start date" }));
    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).getByText(/450,000/)).toBeInTheDocument();
    expect(confirmCharging).not.toHaveBeenCalled();
    await userEvent.click(within(dialog).getByRole("button", { name: "Start charging" }));
    await waitFor(() => expect(refresh).toHaveBeenCalled());
    expect(confirmCharging).toHaveBeenCalledWith("f1", { starts_on: "2027-01-01" });
  });

  it("shows the next charge, without a warning when it is a year away", async () => {
    renderCard();
    expect(screen.getByText("Next charge")).toBeInTheDocument();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Confirm start date" }));
    const dialog = await screen.findByRole("dialog");
    expect(dialog).toHaveTextContent(/the next charge is on .*2028.*every year on that date/i);
    expect(dialog).not.toHaveTextContent(/charged twice/i);
  });

  it("warns on the card and in the dialog when two charges fall close together", async () => {
    renderCard({}, {
      preview: {
        ...preview, first_charge_on: "2026-12-31", period_start: "2026-01-01",
        period_end: "2027-01-01", next_charge_on: "2027-01-01", next_charge_soon: true,
      },
    });
    expect(screen.getByRole("alert")).toHaveTextContent(/charged twice close together/i);
    await userEvent.click(screen.getByRole("button", { name: "Confirm start date" }));
    expect(await screen.findByRole("dialog")).toHaveTextContent(
      /charged twice close together.*2026.*again on.*2027/i,
    );
  });

  it("asks for new figures when the date changes, and blocks confirming until they arrive", async () => {
    let answer: (v: unknown) => void = () => {};
    previewCharging.mockReturnValue(new Promise((resolve) => (answer = resolve)));
    renderCard();
    const date = screen.getByLabelText(/first charge date/i);
    await userEvent.clear(date);
    await userEvent.type(date, "01/02/2027");
    await userEvent.tab();

    await waitFor(() => expect(previewCharging).toHaveBeenCalledWith("f1", "2027-02-01"));
    expect(screen.getByRole("button", { name: "Confirm start date" })).toBeDisabled();
    expect(screen.queryByText(/450,000/)).not.toBeInTheDocument();

    answer({ data: { ...preview, first_charge_on: "2027-02-01", total: "100000.0000" } });
    expect(await screen.findByText(/100,000/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Confirm start date" })).toBeEnabled();
  });

  it("shows the server's reason when a date is refused", async () => {
    previewCharging.mockResolvedValue({
      error: { detail: "The start date cannot be in the past" },
    });
    renderCard();
    const date = screen.getByLabelText(/first charge date/i);
    await userEvent.clear(date);
    await userEvent.type(date, "01/01/2020");
    await userEvent.tab();
    expect(await screen.findByText("The start date cannot be in the past")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Confirm start date" })).toBeDisabled();
  });

  it("shows staff the state without the figures or the button", () => {
    renderCard({}, { canConfirm: false, preview: null });
    expect(screen.getByText("Not charging yet")).toBeInTheDocument();
    expect(screen.queryByRole("button")).not.toBeInTheDocument();
  });

  it("has nothing to confirm once charging, and hides for other fees", () => {
    const { unmount } = renderCard({
      charging_status: "charging", charging_starts_on: "2026-01-01",
    });
    expect(screen.getByText("Charging")).toBeInTheDocument();
    expect(screen.queryByRole("button")).not.toBeInTheDocument();
    unmount();
    renderCard({ charging_status: null, trigger_kind: "manual" });
    expect(screen.queryByText("Automatic charging")).not.toBeInTheDocument();
  });
});
