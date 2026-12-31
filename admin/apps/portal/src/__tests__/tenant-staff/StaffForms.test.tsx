import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { ReactNode } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { Toaster, toast } from "@sacco/ui";
import type { StaffRoleOut, TenantUserOut } from "@sacco/schemas";

const push = vi.fn();
const refresh = vi.fn();
vi.mock("next/navigation", () => ({ useRouter: () => ({ push, refresh, back: vi.fn() }) }));

const create = vi.fn();
const patch = vi.fn();
const resetPassword = vi.fn();
const setRoles = vi.fn();
vi.mock("@/auth/use-auth", () => ({
  useAuth: () => ({ resources: { staff: { create, patch, resetPassword, setRoles } } }),
}));

import { AddStaffForm } from "../../../app/(tenant-authed)/staff/new/_components/AddStaffForm";
import { StaffMemberActions } from "../../../app/(tenant-authed)/staff/[userId]/_components/StaffMemberActions";
import { StaffRolesForm } from "../../../app/(tenant-authed)/staff/[userId]/_components/StaffRolesForm";

const roles: StaffRoleOut[] = ["Cashier", "Loan officer"].map((name, i) => ({
  id: `r${i + 1}`,
  name,
  description: null,
  permissions: [],
  holders: 0,
  created_at: "2026-06-01T00:00:00Z",
  updated_at: "2026-06-01T00:00:00Z",
}));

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

  it("adds a person and says the link was emailed to them", async () => {
    create.mockResolvedValue({
      data: { password_email_on: true },
    });
    show(<AddStaffForm canAddAdmin />);
    await userEvent.type(screen.getByLabelText(/email/i), "sam@sacco.test");
    await userEvent.type(screen.getByLabelText(/full name/i), "Sam Desk");
    await userEvent.click(screen.getByRole("button", { name: /add staff member/i }));
    expect(await screen.findByText(/sam@sacco.test will get an email/i)).toBeInTheDocument();
    expect(push).toHaveBeenCalledWith("/staff");
    expect(create).toHaveBeenCalledWith({
      email: "sam@sacco.test",
      full_name: "Sam Desk",
      is_admin: false,
    });
  });

  it("gives a new person several roles at once", async () => {
    create.mockResolvedValue({ data: { password_email_on: true } });
    show(<AddStaffForm canAddAdmin={false} roles={roles} />);
    expect(screen.queryByRole("checkbox", { name: /sacco admin/i })).not.toBeInTheDocument();
    await userEvent.type(screen.getByLabelText(/email/i), "sam@sacco.test");
    await userEvent.type(screen.getByLabelText(/full name/i), "Sam Desk");
    await userEvent.click(screen.getByRole("checkbox", { name: /cashier/i }));
    await userEvent.click(screen.getByRole("checkbox", { name: /loan officer/i }));
    await userEvent.click(screen.getByRole("button", { name: /add staff member/i }));
    await waitFor(() =>
      expect(create).toHaveBeenCalledWith(expect.objectContaining({ role_ids: ["r1", "r2"] })),
    );
  });

  it("changes the roles of one person, and says why when refused", async () => {
    setRoles.mockResolvedValueOnce({ error: { detail: "You can only give out what you can do yourself" } });
    setRoles.mockResolvedValueOnce({ data: {} });
    show(<StaffRolesForm user={{ ...user, roles: [{ id: "r1", name: "Cashier" }] }} roles={roles} />);
    expect(screen.getByRole("checkbox", { name: /cashier/i })).toBeChecked();
    await userEvent.click(screen.getByRole("checkbox", { name: /cashier/i }));
    await userEvent.click(screen.getByRole("checkbox", { name: /loan officer/i }));
    await userEvent.click(screen.getByRole("button", { name: "Save roles" }));
    expect(await screen.findByText(/only give out what you can do/i)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Save roles" }));
    expect(await screen.findByText("Roles saved")).toBeInTheDocument();
    expect(setRoles).toHaveBeenLastCalledWith("u1", ["r2"]);
  });

  it("adds an admin when the box is ticked", async () => {
    create.mockResolvedValue({
      data: { password_email_on: true },
    });
    show(<AddStaffForm canAddAdmin />);
    await userEvent.type(screen.getByLabelText(/email/i), "sam@sacco.test");
    await userEvent.type(screen.getByLabelText(/full name/i), "Sam Desk");
    await userEvent.click(screen.getByRole("checkbox", { name: /sacco admin/i }));
    await userEvent.click(screen.getByRole("button", { name: /add staff member/i }));
    await waitFor(() =>
      expect(create).toHaveBeenCalledWith(expect.objectContaining({ is_admin: true })),
    );
  });

  it("says so when the system can't send email", async () => {
    resetPassword.mockResolvedValue({ data: { user_id: "u1", password_email_on: false } });
    show(<StaffMemberActions canMakeAdmin user={user} />);
    await userEvent.click(screen.getByRole("button", { name: /email a password link/i }));
    expect(await screen.findByText(/email is switched off/i)).toBeInTheDocument();
  });

  it("emails a new password link to the person", async () => {
    resetPassword.mockResolvedValue({ data: { user_id: "u1", password_email_on: true } });
    show(<StaffMemberActions canMakeAdmin user={user} />);
    await userEvent.click(screen.getByRole("button", { name: /email a password link/i }));
    expect(await screen.findByText(/ada@sacco.test will get an email/i)).toBeInTheDocument();
    expect(resetPassword).toHaveBeenCalledWith("u1");
  });

  it("saves a role change and refreshes the page", async () => {
    patch.mockResolvedValue({ data: {} });
    show(<StaffMemberActions canMakeAdmin user={user} />);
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
    show(<StaffMemberActions canMakeAdmin user={{ ...user, is_admin: true }} />);
    await userEvent.click(screen.getByRole("checkbox", { name: /active/i }));
    await userEvent.click(screen.getByRole("button", { name: /save changes/i }));
    expect(await screen.findByText(/at least one active admin/i)).toBeInTheDocument();
  });
});
