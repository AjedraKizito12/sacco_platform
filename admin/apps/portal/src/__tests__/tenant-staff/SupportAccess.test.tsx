import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { NuqsTestingAdapter } from "nuqs/adapters/testing";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { Toaster, toast } from "@sacco/ui";
import type { SaccoSupportAccessOut } from "@sacco/schemas";

const refresh = vi.fn();
vi.mock("next/navigation", () => ({ useRouter: () => ({ refresh }) }));

const approve = vi.fn();
const reject = vi.fn();
const end = vi.fn();
vi.mock("@/auth/use-auth", () => ({
  useAuth: () => ({ resources: { supportAccess: { approve, reject, end } } }),
}));

import { SupportAccessScreen } from "../../../app/(tenant-authed)/support-access/_components/SupportAccessScreen";

const data: SaccoSupportAccessOut = {
  access_minutes: 30,
  requests: [
    {
      id: "q1",
      requested_by_name: "Pat Help",
      requested_by_email: "pat@platform.test",
      reason: "Checking a report that will not open",
      requested_at: "2026-12-28T09:00:00Z",
      expires_at: "2026-12-29T09:00:00Z",
    },
  ],
  sessions: [
    {
      id: "s1",
      visitor_name: "Lee Desk",
      visitor_email: "lee@platform.test",
      reason: "Looking at a missing receipt",
      started_at: "2026-12-28T09:00:00Z",
      expires_at: "2026-12-28T09:30:00Z",
    },
  ],
};

function show(d = data) {
  return render(
    <NuqsTestingAdapter>
      <QueryClientProvider client={new QueryClient()}>
        <SupportAccessScreen data={d} />
        <Toaster />
      </QueryClientProvider>
    </NuqsTestingAdapter>,
  );
}

describe("SupportAccessScreen", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    toast.dismiss();
    for (const fn of [approve, reject, end]) fn.mockResolvedValue({ data: {} });
  });

  it("shows who asks and why, and approves only after a confirmation", async () => {
    show();
    expect(screen.getByText("Pat Help")).toBeInTheDocument();
    expect(screen.getByText(/report that will not open/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Allow" }));
    expect(approve).not.toHaveBeenCalled();
    expect(screen.getByText(/for 30 minutes/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Allow access" }));
    await waitFor(() => expect(approve).toHaveBeenCalledWith("q1"));
    await waitFor(() => expect(refresh).toHaveBeenCalled());
  });

  it("refuses a request", async () => {
    show();
    await userEvent.click(screen.getByRole("button", { name: "Refuse" }));
    await userEvent.click(screen.getByRole("button", { name: "Refuse access" }));
    await waitFor(() => expect(reject).toHaveBeenCalledWith("q1"));
  });

  it("ends access that is running", async () => {
    show();
    await userEvent.click(screen.getByRole("button", { name: "End now" }));
    await userEvent.click(screen.getByRole("button", { name: "End access" }));
    await waitFor(() => expect(end).toHaveBeenCalledWith("s1"));
  });

  it("says plainly when nobody is asking or looking", () => {
    show({ ...data, requests: [], sessions: [] });
    expect(screen.getByText("No requests")).toBeInTheDocument();
    expect(screen.getByText("Nobody has access")).toBeInTheDocument();
  });
});
