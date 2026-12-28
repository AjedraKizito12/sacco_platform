import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { ReactNode } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { Toaster, toast } from "@sacco/ui";
import type { TenantUserOut } from "@sacco/schemas";

const push = vi.fn();
const refresh = vi.fn();
vi.mock("next/navigation", () => ({ useRouter: () => ({ push, refresh, back: vi.fn() }) }));

const create = vi.fn();
const patch = vi.fn();
const resetPassword = vi.fn();
vi.mock("@/auth/use-auth", () => ({
  useAuth: () => ({ resources: { staff: { create, patch, resetPassword } } }),
}));

import { AddStaffForm } from "../../../app/(tenant-authed)/staff/new/_components/AddStaffForm";
import { StaffMemberActions } from "../../../app/(tenant-authed)/staff/[userId]/_components/StaffMemberActions";

const user: TenantUserOut = {
  id: "u1",
  email: "ada@sacco.test",
  full_name: "Ada Loan",
  is_active: true,
  is_admin: false,
  last_login_at: null,
  created_at: "2026-06-01T00:00:00Z",
  updated_at: "2026-06-01T00:00:00Z",
};

function show(ui: ReactNode) {
  return render(
    <QueryClientProvider client={new QueryClient()}>
      {ui}
      <Toaster />
    </QueryClientProvider>,
  );
}

describe("SACCO staff forms", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    toast.dismiss();
  });

  it("adds an account manager by default and shows their code once", async () => {
    create.mockResolvedValue({
      data: { password_reset_token: "TKN-1", password_reset_expires_in: 86400 },
    });
    show(<AddStaffForm slug="alpha" />);
    await userEvent.type(screen.getByLabelText(/email/i), "sam@sacco.test");
    await userEvent.type(screen.getByLabelText(/full name/i), "Sam Desk");
    await userEvent.click(screen.getByRole("button", { name: /add staff member/i }));
    expect(await screen.findByText("TKN-1")).toBeInTheDocument();
    expect(create).toHaveBeenCalledWith({
      email: "sam@sacco.test",
      full_name: "Sam Desk",
      is_admin: false,
    });
  });

  it("adds an admin when the box is ticked", async () => {
    create.mockResolvedValue({
      data: { password_reset_token: "TKN-1", password_reset_expires_in: 86400 },
    });
    show(<AddStaffForm slug="alpha" />);
    await userEvent.type(screen.getByLabelText(/email/i), "sam@sacco.test");
    await userEvent.type(screen.getByLabelText(/full name/i), "Sam Desk");
    await userEvent.click(screen.getByRole("checkbox", { name: /sacco admin/i }));
    await userEvent.click(screen.getByRole("button", { name: /add staff member/i }));
    await waitFor(() =>
      expect(create).toHaveBeenCalledWith(expect.objectContaining({ is_admin: true })),
    );
  });

  it("saves a role change and refreshes the page", async () => {
    patch.mockResolvedValue({ data: {} });
    show(<StaffMemberActions user={user} slug="alpha" />);
    await userEvent.click(screen.getByRole("checkbox", { name: /sacco admin/i }));
    await userEvent.click(screen.getByRole("button", { name: /save changes/i }));
    await waitFor(() =>
      expect(patch).toHaveBeenCalledWith("u1", {
        full_name: "Ada Loan",
        is_active: true,
        is_admin: true,
      }),
    );
    await waitFor(() => expect(refresh).toHaveBeenCalled());
  });

  it("shows why the last admin can't be removed", async () => {
    patch.mockResolvedValue({ error: { detail: "A SACCO must keep at least one active admin" } });
    show(<StaffMemberActions user={{ ...user, is_admin: true }} slug="alpha" />);
    await userEvent.click(screen.getByRole("checkbox", { name: /active/i }));
    await userEvent.click(screen.getByRole("button", { name: /save changes/i }));
    expect(await screen.findByText(/at least one active admin/i)).toBeInTheDocument();
  });
});
