import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { MemberOut } from "@sacco/schemas";

const refresh = vi.fn();
vi.mock("next/navigation", () => ({ useRouter: () => ({ refresh }) }));

const enablePortalAccess = vi.fn();
vi.mock("@/auth/use-auth", () => ({
  useAuth: () => ({ resources: { members: { enablePortalAccess } } }),
}));

import { PortalAccessCard } from "../../../app/(tenant-authed)/members/[id]/_components/PortalAccessCard";

const member = {
  id: "m1",
  full_name: "Jane Doe",
  email: "jane@sacco.test",
  status: "active",
  portal_enabled: false,
} as MemberOut;

function show(over: Partial<MemberOut> = {}) {
  render(
    <QueryClientProvider client={new QueryClient()}>
      <PortalAccessCard member={{ ...member, ...over }} slug="alpha" />
    </QueryClientProvider>,
  );
}

describe("PortalAccessCard", () => {
  beforeEach(() => vi.clearAllMocks());

  it.each([
    [true, /jane@sacco.test will also get an email/i],
    [false, /the member gets no email/i],
  ])("shows staff the code and whether the member is emailed (%s)", async (on, message) => {
    enablePortalAccess.mockResolvedValue({
      data: { set_password_token: "CODE-1", expires_in: 86400, password_email_on: on },
    });
    show();
    await userEvent.click(screen.getByRole("button", { name: /set up portal access/i }));
    expect(await screen.findByText("CODE-1")).toBeInTheDocument();
    expect(screen.getByText(message)).toBeInTheDocument();
    expect(enablePortalAccess).toHaveBeenCalledWith("m1");
    expect(refresh).toHaveBeenCalled();
    await userEvent.click(screen.getByRole("button", { name: /recorded this/i }));
    expect(screen.queryByText("CODE-1")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: /new password code/i })).toBeEnabled();
  });

  it.each([
    [{ email: null }, /sign in with their email/i],
    [{ status: "pending" }, /only active members/i],
  ])("explains why access can't be set up: %o", (over, reason) => {
    show(over);
    expect(screen.getByText(reason)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /set up portal access/i })).toBeDisabled();
  });

  it("offers a new code once access is on", () => {
    show({ portal_enabled: true });
    expect(screen.getByRole("button", { name: /new password code/i })).toBeEnabled();
  });
});
