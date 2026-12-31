import type { ReactElement } from "react";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { TenantCurrencyProvider, Toaster, toast } from "@sacco/ui";
import type { ReversalNote, SavingsTransactionOut } from "@sacco/schemas";

vi.mock("@sacco/ui", async (importActual) => ({
  ...(await importActual<typeof import("@sacco/ui")>()),
  useTableUrlState: () => ({
    page: 1, pageSize: 25, sortColumn: null, sortDirection: "asc" as const, filters: {},
    density: "default" as const, setPage: vi.fn(), setPageSize: vi.fn(), setSort: vi.fn(),
    setFilter: vi.fn(), setFilters: vi.fn(), setDensity: vi.fn(), reset: vi.fn(),
  }),
}));
const refresh = vi.fn();
vi.mock("next/navigation", () => ({
  useRouter: () => ({ refresh, push: vi.fn(), replace: vi.fn() }),
  useSearchParams: () => new URLSearchParams(),
  usePathname: () => "/savings/accounts/a1",
}));
const request = vi.fn();
vi.mock("@/auth/use-auth", () => ({ useAuth: () => ({ resources: { reversals: { request } } }) }));

import { MemberTransactionsTable } from "../../app/member/(authed)/savings/[id]/_components/MemberTransactionsTable";
import { TransactionsTable } from "../../app/(tenant-authed)/savings/accounts/[id]/_components/TransactionsTable";
import { signIn } from "./staff-user";

function txn(
  id: string,
  note: Partial<ReversalNote> | null,
  more: Partial<SavingsTransactionOut> = {},
): SavingsTransactionOut {
  return {
    id, savings_account_id: "a1", transaction_type: "deposit", posted_at: "2026-06-21T00:00:00Z",
    amount: "500.0000", narration: null, journal_entry_id: `je-${id}`, posted_by: "u1",
    can_reverse: false,
    reversal: note && {
      status: "pending", other_id: null, at: null, reason: null, approval_request_id: null, ...note,
    },
    ...more,
  };
}

function show(table: ReactElement) {
  return render(
    <QueryClientProvider client={new QueryClient()}>
      <TenantCurrencyProvider currency="UGX" timeZone="Africa/Kampala">{table}</TenantCurrencyProvider>
      <Toaster />
    </QueryClientProvider>,
  );
}

const PAIR = [
  txn("t1", { status: "reversed", other_id: "t2", reason: "Entered twice" }),
  txn("t2", { status: "reversal", other_id: "t1", reason: "Entered twice" }, {
    transaction_type: "withdrawal", posted_at: "2026-06-25T00:00:00Z",
  }),
];

async function fillIn(reason: string) {
  await userEvent.click(screen.getByRole("button", { name: "Request reversal" }));
  const dialog = await screen.findByRole("dialog");
  await userEvent.type(within(dialog).getByLabelText(/reason/i), reason);
  await userEvent.click(within(dialog).getByRole("button", { name: "Request reversal" }));
}

describe("reversals", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    toast.dismiss();
    signIn();
  });

  it("shows both entries, linked to each other, and offers neither for reversal", () => {
    show(<TransactionsTable rows={PAIR} />);
    const [, first, second] = screen.getAllByRole("row");
    expect(within(first!).getByText("Reversed")).toBeInTheDocument();
    expect(within(first!).getByText("25 Jun 2026")).toBeInTheDocument();
    expect(within(first!).getByRole("link", { name: "View reversal" })).toHaveAttribute(
      "href", "/ledger/journal-entries/je-t2",
    );
    expect(within(second!).getByRole("link", { name: "View original" })).toHaveAttribute(
      "href", "/ledger/journal-entries/je-t1",
    );
    expect(screen.getAllByText("Entered twice")).toHaveLength(2);
    expect(screen.queryByRole("button", { name: "Request reversal" })).toBeNull();
  });

  it("links a waiting request, and hides ledger links from staff who can't open them", () => {
    signIn(["savings.view", "reversals.request"]);
    show(<TransactionsTable rows={[...PAIR, txn("t3", { approval_request_id: "ar1" })]} />);
    expect(screen.getByText("Reversal requested")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "View request" })).toHaveAttribute("href", "/approvals/ar1");
    expect(screen.queryByRole("link", { name: "View reversal" })).toBeNull();
  });

  it("offers it only to staff who may ask", () => {
    signIn(["savings.view", "reversals.approve"]);
    show(<TransactionsTable rows={[txn("t1", null, { can_reverse: true })]} />);
    expect(screen.queryByRole("button", { name: "Request reversal" })).toBeNull();
  });

  it("needs a reason and a confirmation before it asks", async () => {
    request.mockResolvedValue({ data: { approval_request_id: "ar1", status: "pending" } });
    show(<TransactionsTable rows={[txn("t1", null, { can_reverse: true })]} />);
    await fillIn("no");
    expect(await screen.findByText(/at least 5 characters/i)).toBeInTheDocument();
    await userEvent.type(screen.getByLabelText(/reason/i), "t the right member");
    await userEvent.click(
      within(screen.getByRole("dialog")).getByRole("button", { name: "Request reversal" }),
    );
    expect(await screen.findByText(/create an approval request, not execute/i)).toBeInTheDocument();
    expect(request).not.toHaveBeenCalled();
    await userEvent.click(screen.getByRole("button", { name: /create approval request/i }));

    expect(await screen.findByText(/pending approval/i)).toBeInTheDocument();
    expect(request).toHaveBeenCalledWith({
      kind: "savings_transaction", transaction_id: "t1", reason: "not the right member",
      idempotency_key: expect.any(String),
    });
    expect(refresh).toHaveBeenCalled();
  });

  it("says why it was refused, and tries again with the same key", async () => {
    request.mockResolvedValue({ error: { detail: "Only 300.00 is still free." } });
    show(<TransactionsTable rows={[txn("t1", null, { can_reverse: true })]} />);
    await fillIn("Entered twice");
    const confirm = await screen.findByRole("button", { name: /create approval request/i });
    await userEvent.click(confirm);
    expect(await screen.findByText("Only 300.00 is still free.")).toBeInTheDocument();
    await waitFor(() => expect(confirm).toBeEnabled());
    await userEvent.click(confirm);
    await waitFor(() => expect(request).toHaveBeenCalledTimes(2));
    const keys = request.mock.calls.map(([body]) => body.idempotency_key);
    expect(keys[0]).toBe(keys[1]);
    expect(refresh).not.toHaveBeenCalled();
  });

  it("shows members both entries without buttons or staff links", () => {
    show(<MemberTransactionsTable rows={[...PAIR, txn("t3", null, { can_reverse: true })]} />);
    expect(screen.getByText("Reversed")).toBeInTheDocument();
    expect(screen.queryByRole("link")).toBeNull();
    expect(screen.queryByRole("button", { name: "Request reversal" })).toBeNull();
  });
});
