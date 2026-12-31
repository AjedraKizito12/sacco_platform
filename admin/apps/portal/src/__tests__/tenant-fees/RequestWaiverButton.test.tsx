import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { TenantCurrencyProvider, Toaster, toast } from "@sacco/ui";

const refresh = vi.fn();
vi.mock("next/navigation", () => ({ useRouter: () => ({ refresh }) }));
const requestWaiver = vi.fn();
vi.mock("@/auth/use-auth", () => ({
  useAuth: () => ({ resources: { fees: { requestWaiver } } }),
}));

import { RequestWaiverButton } from "../../../app/(tenant-authed)/fees/assessments/[id]/_components/RequestWaiverButton";
import { signIn } from "../staff-user";

function show(forLoan = false) {
  return render(
    <QueryClientProvider client={new QueryClient()}>
      <TenantCurrencyProvider currency="UGX" timeZone="Africa/Kampala">
        <RequestWaiverButton assessmentId="a1" owed="6000.0000" forLoan={forLoan} />
      </TenantCurrencyProvider>
      <Toaster />
    </QueryClientProvider>,
  );
}

async function fillIn(reason: string) {
  await userEvent.click(screen.getByRole("button", { name: "Request waiver" }));
  const dialog = await screen.findByRole("dialog");
  await userEvent.type(within(dialog).getByLabelText(/reason/i), reason);
  await userEvent.click(within(dialog).getByRole("button", { name: "Request waiver" }));
}

describe("RequestWaiverButton", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    toast.dismiss();
    signIn();
  });

  it("is offered only to staff who may ask", () => {
    signIn(["fees.view", "fees.waive_approve"]);
    show();
    expect(screen.queryByRole("button")).toBeNull();
  });

  it("says what is forgiven, and needs a reason and a confirmation", async () => {
    requestWaiver.mockResolvedValue({ data: { approval_request_id: "ar1", status: "pending" } });
    show();
    await fillIn("no");
    expect(await screen.findByText(/at least 5 characters/i)).toBeInTheDocument();
    expect(screen.getByRole("dialog")).toHaveTextContent(/6,000.*still owed is forgiven/);
    await userEvent.type(screen.getByLabelText(/reason/i), "t able to pay");
    await userEvent.click(
      within(screen.getByRole("dialog")).getByRole("button", { name: "Request waiver" }),
    );
    expect(await screen.findByText(/create an approval request, not execute/i)).toBeInTheDocument();
    expect(requestWaiver).not.toHaveBeenCalled();
    await userEvent.click(screen.getByRole("button", { name: /create approval request/i }));

    expect(await screen.findByText(/pending approval/i)).toBeInTheDocument();
    expect(requestWaiver).toHaveBeenCalledWith("a1", {
      reason: "not able to pay", idempotency_key: expect.any(String),
    });
    expect(refresh).toHaveBeenCalled();
  });

  it("says why it was refused, and tries again with the same key", async () => {
    requestWaiver.mockResolvedValue({ error: { detail: "Nothing is owed any more." } });
    show(true);
    await fillIn("Charged by mistake");
    const confirm = await screen.findByRole("button", { name: /create approval request/i });
    await userEvent.click(confirm);
    expect(await screen.findByText("Nothing is owed any more.")).toBeInTheDocument();
    await waitFor(() => expect(confirm).toBeEnabled());
    await userEvent.click(confirm);
    await waitFor(() => expect(requestWaiver).toHaveBeenCalledTimes(2));
    const keys = requestWaiver.mock.calls.map(([, body]) => body.idempotency_key);
    expect(keys[0]).toBe(keys[1]);
    expect(refresh).not.toHaveBeenCalled();
  });
});
