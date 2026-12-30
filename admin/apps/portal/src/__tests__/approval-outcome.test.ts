import { beforeEach, describe, expect, it, vi } from "vitest";
import type { ApprovalRequestOut } from "@sacco/schemas";

const { success, error } = vi.hoisted(() => ({ success: vi.fn(), error: vi.fn() }));
vi.mock("@sacco/ui", () => ({ toast: { success, error } }));

import { toastApprovalOutcome } from "@/lib/approval-outcome";

const request = (over: Partial<ApprovalRequestOut>) => over as ApprovalRequestOut;

describe("toastApprovalOutcome", () => {
  beforeEach(() => vi.clearAllMocks());

  it("says why an approved operation could not run", () => {
    toastApprovalOutcome(
      request({ status: "execution_failed", execution_result: { error: "Insufficient balance" } }),
    );
    expect(success).not.toHaveBeenCalled();
    expect(error).toHaveBeenCalledWith(expect.stringMatching(/could not run/), {
      description: "Insufficient balance",
    });
  });

  it("does not claim it ran while more approvals are needed", () => {
    toastApprovalOutcome(request({ status: "pending" }));
    expect(success).toHaveBeenCalledWith("Approval recorded", expect.anything());
  });

  it("confirms an executed operation", () => {
    toastApprovalOutcome(request({ status: "executed" }));
    expect(success).toHaveBeenCalledWith("Request approved", expect.anything());
  });
});
