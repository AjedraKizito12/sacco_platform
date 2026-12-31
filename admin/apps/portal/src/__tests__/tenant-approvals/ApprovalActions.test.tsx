import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { Toaster, toast } from "@sacco/ui";

const refresh = vi.fn();
vi.mock("next/navigation", () => ({ useRouter: () => ({ refresh, push: vi.fn() }) }));

const approveTenant = vi.fn();
const rejectTenant = vi.fn();
const cancelTenant = vi.fn();
const rejectApplication = vi.fn();
const withdrawApplication = vi.fn();
vi.mock("@/auth/use-auth", () => ({
  useAuth: () => ({ resources: {
      makerChecker: { approveTenant, rejectTenant, cancelTenant },
      credit: { rejectApplication, withdrawApplication },
    },
  }),
}));

import { ApprovalActions } from "../../../app/(tenant-authed)/approvals/[id]/_components/ApprovalActions";

const A = "550e8400-e29b-41d4-a716-446655440000"; // request id
const ME = "550e8400-e29b-41d4-a716-446655440001";
const OTHER = "550e8400-e29b-41d4-a716-446655440002";

function renderActions(props: {
  status: string;
  requestedBy: string;
  currentUserId: string;
  loanApplicationId?: string;
  blockedReason?: string;
  canDecide?: boolean;
  hasApproved?: boolean;
}) {
  const qc = new QueryClient();
  return render(
    <QueryClientProvider client={qc}>
      <ApprovalActions
        requestId={A}
        subjectLabel="Write off loan"
        status={props.status}
        requestedBy={props.requestedBy}
        currentUserId={props.currentUserId}
        canDecide={props.canDecide ?? props.requestedBy !== props.currentUserId}
        hasApproved={props.hasApproved ?? false}
        {...(props.loanApplicationId ? { loanApplicationId: props.loanApplicationId } : {})}
        {...(props.blockedReason ? { blockedReason: props.blockedReason } : {})}
      />
      <Toaster />
    </QueryClientProvider>,
  );
}

describe("ApprovalActions", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    toast.dismiss();
  });

  it("disables Approve and says why while the loan can't be approved", () => {
    renderActions({
      status: "pending",
      requestedBy: OTHER,
      currentUserId: ME,
      loanApplicationId: "a1",
      blockedReason: "Ben has not accepted yet",
    });
    const approve = screen.getByRole("button", { name: "Approve" });
    expect(approve).toBeDisabled();
    expect(approve).toHaveAccessibleDescription("Ben has not accepted yet");
    expect(screen.getByRole("button", { name: "Reject" })).toBeEnabled();
  });

  it("non-self pending shows Approve + Reject and approves", async () => {
    approveTenant.mockResolvedValue({ data: {}, error: undefined });
    renderActions({ status: "pending", requestedBy: OTHER, currentUserId: ME });

    await userEvent.click(screen.getByRole("button", { name: "Approve" }));
    await userEvent.click(screen.getByRole("button", { name: "Approve and execute" }));

    await waitFor(() => expect(approveTenant).toHaveBeenCalledWith(A, expect.any(Object)));
  });

  it("self request shows Cancel + notice, hides Approve", () => {
    renderActions({ status: "pending", requestedBy: ME, currentUserId: ME });
    expect(screen.queryByRole("button", { name: "Approve" })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Cancel request" })).toBeInTheDocument();
  });

  it.each([
    [false, /your roles don't let you decide/i],
    [true, /someone else must approve it too/i],
  ])("explains why someone can't decide (already approved: %s)", (hasApproved, why) => {
    renderActions({
      status: "pending", requestedBy: OTHER, currentUserId: ME, canDecide: false, hasApproved,
    });
    expect(screen.getByText(why)).toBeInTheDocument();
    expect(screen.queryByRole("button")).not.toBeInTheDocument();
  });

  it("renders no actions when not pending", () => {
    renderActions({ status: "approved", requestedBy: OTHER, currentUserId: ME });
    expect(screen.queryByRole("button", { name: "Approve" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Reject" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Cancel request" })).not.toBeInTheDocument();
  });

  it("rejects a loan application through the application, not just its approval", async () => {
    rejectApplication.mockResolvedValue({ data: {}, error: undefined });
    renderActions({
      status: "pending", requestedBy: OTHER, currentUserId: ME, loanApplicationId: "app-1",
    });
    await userEvent.click(screen.getByRole("button", { name: "Reject" }));
    await userEvent.type(screen.getByLabelText(/reason/i), "Income could not be verified");
    await userEvent.click(screen.getAllByRole("button", { name: "Reject" }).at(-1)!);
    await waitFor(() =>
      expect(rejectApplication).toHaveBeenCalledWith("app-1", {
        reason: "Income could not be verified",
      }),
    );
    expect(rejectTenant).not.toHaveBeenCalled();
  });
});
