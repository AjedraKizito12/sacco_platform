// admin/apps/portal/src/__tests__/tenant-members/PendingStatusChanges.test.tsx
import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { TenantCurrencyProvider } from "@sacco/ui";
import type { ApprovalRequestOut } from "@sacco/schemas";
import { PendingStatusChanges } from "../../../app/(tenant-authed)/members/[id]/_components/PendingStatusChanges";

const request: ApprovalRequestOut = {
  id: "a1", operation_type: "members.change_status",
  payload: { member_id: "m1", new_status: "suspended" }, requested_by: "u1",
  requested_at: "2026-12-29T10:00:00Z", required_approvals: 1, current_approvals: 0,
  status: "pending", expires_at: null, executed_at: null, execution_result: null,
  rejection_reason: null,
};

function show(requests: ApprovalRequestOut[], currentUserId = "u1") {
  render(
    <TenantCurrencyProvider currency="UGX" timeZone="Africa/Kampala">
      <PendingStatusChanges memberId="m1" requests={requests} currentUserId={currentUserId} />
    </TenantCurrencyProvider>,
  );
}

describe("PendingStatusChanges", () => {
  it("says the change is waiting for a second person and links to it", () => {
    show([request]);
    expect(screen.getByRole("status")).toHaveTextContent(
      /status change to suspended requested by you/i,
    );
    expect(screen.getByRole("status")).toHaveTextContent(/requires 1 more approval/i);
    expect(screen.getByRole("link", { name: "Review" })).toHaveAttribute("href", "/approvals/a1");
  });

  it("does not claim someone else's request as yours", () => {
    show([request], "u2");
    expect(screen.getByRole("status")).toHaveTextContent(/another staff member/i);
  });

  it("shows a waiting correction of identity details", () => {
    show([{ ...request, operation_type: "members.change_identity", payload: { member_id: "m1" } }]);
    expect(screen.getByRole("status")).toHaveTextContent(/correction of identity details/i);
  });

  it("ignores other members and decided requests", () => {
    show([
      { ...request, id: "a2", payload: { member_id: "m2", new_status: "exited" } },
      { ...request, id: "a3", status: "executed" },
    ]);
    expect(screen.queryByRole("status")).not.toBeInTheDocument();
  });
});
