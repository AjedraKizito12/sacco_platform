// admin/apps/portal/src/__tests__/tenant-fees/RecordCollectionButton.test.tsx
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { TenantCurrencyProvider, Toaster, toast } from "@sacco/ui";
import type { GlAccountOption } from "@/lib/gl-accounts";

const refresh = vi.fn();
vi.mock("next/navigation", () => ({ useRouter: () => ({ refresh }) }));

const recordCollection = vi.fn();
vi.mock("@/auth/use-auth", () => ({
  useAuth: () => ({ resources: { fees: { recordCollection } } }),
}));

import {
  RecordCollectionButton,
} from "../../../app/(tenant-authed)/fees/assessments/[id]/_components/RecordCollectionButton";

const CA = "550e8400-e29b-41d4-a716-446655440010";
const A1 = "550e8400-e29b-41d4-a716-446655440020";
const glAccounts: GlAccountOption[] = [
  { id: CA, code: "1010", name: "Cash", usable_for: ["cash_payment"] },
  { id: "550e8400-e29b-41d4-a716-446655440077", code: "2300", name: "Payroll Clearing", usable_for: ["fee_journal_voucher"] },
];

function renderButton(status: string) {
  const qc = new QueryClient();
  return render(
    <QueryClientProvider client={qc}>
      <TenantCurrencyProvider currency="UGX" timeZone="Africa/Kampala">
        <RecordCollectionButton assessmentId={A1} status={status} glAccounts={glAccounts} />
      </TenantCurrencyProvider>
      <Toaster />
    </QueryClientProvider>,
  );
}

describe("RecordCollectionButton", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    toast.dismiss();
  });

  it("records a collection", async () => {
    recordCollection.mockResolvedValue({ data: { id: "c1" }, error: undefined });
    renderButton("assessed");
    await userEvent.click(screen.getByRole("button", { name: /record collection/i }));
    await userEvent.type(screen.getByLabelText(/amount/i), "5000");
    await userEvent.click(screen.getByLabelText(/ledger account/i));
    await userEvent.click(await screen.findByRole("option", { name: /Cash/ }));
    await userEvent.click(screen.getByRole("button", { name: /^record$/i }));

    expect(await screen.findByText(/collection recorded/i)).toBeInTheDocument();
    expect(recordCollection).toHaveBeenCalledWith(
      expect.objectContaining({
        fee_assessment_id: A1,
        amount: "5000",
        method: "cash",
        contra_account_id: CA,
      }),
    );
  });

  it("renders nothing when the assessment is paid", () => {
    renderButton("paid");
    expect(screen.queryByRole("button", { name: /record collection/i })).not.toBeInTheDocument();
  });

  it("gives a second collection its own key", async () => {
    recordCollection.mockResolvedValue({ data: { id: "c1" }, error: undefined });
    renderButton("partially_paid");
    for (const amount of ["1000", "2000"]) {
      await userEvent.click(screen.getByRole("button", { name: /record collection/i }));
      await userEvent.type(screen.getByLabelText(/amount/i), amount);
      await userEvent.click(screen.getByLabelText(/ledger account/i));
      await userEvent.click(await screen.findByRole("option", { name: /Cash/ }));
      await userEvent.click(screen.getByRole("button", { name: /^record$/i }));
      await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    }
    expect(recordCollection).toHaveBeenCalledTimes(2);
    const keys = recordCollection.mock.calls.map(
      (c) => (c[0] as { idempotency_key: string }).idempotency_key,
    );
    expect(keys[0]).toBeTruthy();
    expect(keys[1]).not.toBe(keys[0]);
  });

  it("switches the ledger account with the method", async () => {
    renderButton("assessed");
    await userEvent.click(screen.getByRole("button", { name: /record collection/i }));
    expect(screen.getByLabelText(/ledger account/i)).toHaveTextContent("1010 — Cash");
    await userEvent.click(screen.getByLabelText(/method/i));
    await userEvent.click(await screen.findByRole("option", { name: "Journal voucher" }));
    expect(screen.getByLabelText(/ledger account/i)).toHaveTextContent("2300 — Payroll Clearing");
  });
});
