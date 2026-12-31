import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { ComponentProps } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { Toaster, toast } from "@sacco/ui";
import type { StaffPermissionAreaOut, StaffRoleOut } from "@sacco/schemas";

const push = vi.fn();
const refresh = vi.fn();
vi.mock("next/navigation", () => ({ useRouter: () => ({ push, refresh }) }));

const createRole = vi.fn();
const patchRole = vi.fn();
const deleteRole = vi.fn();
const putSettings = vi.fn();
vi.mock("@/auth/use-auth", () => ({
  useAuth: () => ({
    resources: { staff: { createRole, patchRole, deleteRole }, makerChecker: { putSettings } },
  }),
}));

import { RoleEditor } from "@/components/staff/RoleEditor";
import { ApprovalRulesForm } from "../../../app/(tenant-authed)/organization/approval-rules/_components/ApprovalRulesForm";

const perm = (key: string, label: string, needs: string[] = [], admin_only = false) => ({
  key, label, kind: "work" as const, needs, admin_only, held_by_admin: true,
});
const areas: StaffPermissionAreaOut[] = [
  { key: "members", label: "Members", permissions: [perm("members.view", "See members")] },
  {
    key: "savings",
    label: "Savings",
    permissions: [
      perm("savings.view", "See savings"),
      perm("savings.deposit", "Take deposits", ["savings.view", "members.view"]),
    ],
  },
  {
    key: "settings",
    label: "Settings",
    permissions: [perm("settings.support_access", "Allow support", [], true)],
  },
];
const cashier: StaffRoleOut = {
  id: "r1",
  name: "Cashier",
  description: "Till",
  permissions: ["members.view", "savings.view", "savings.deposit"],
  holders: 0,
  created_at: "2026-06-01T00:00:00Z",
  updated_at: "2026-06-01T00:00:00Z",
};

function show(props: Partial<ComponentProps<typeof RoleEditor>> = {}) {
  return render(
    <QueryClientProvider client={new QueryClient()}>
      <RoleEditor areas={areas} canEdit {...props} />
      <Toaster />
    </QueryClientProvider>,
  );
}
const box = (name: string) => screen.getByRole("checkbox", { name });

describe("RoleEditor", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    toast.dismiss();
  });

  it("creates a role; a permission brings what it needs, and takes it along when cleared", async () => {
    createRole.mockResolvedValue({ data: cashier });
    show();
    expect(screen.queryByText("Allow support")).not.toBeInTheDocument();
    await userEvent.type(screen.getByLabelText(/^name/i), "Teller");
    await userEvent.click(box("Take deposits"));
    expect(box("See members")).toBeChecked();
    expect(box("See savings")).toBeChecked();
    await userEvent.click(box("See savings"));
    expect(box("Take deposits")).not.toBeChecked();
    expect(box("See members")).toBeChecked();
    await userEvent.click(screen.getByRole("button", { name: "Create role" }));
    await waitFor(() =>
      expect(createRole).toHaveBeenCalledWith({
        name: "Teller",
        description: null,
        permissions: ["members.view"],
      }),
    );
    expect(push).toHaveBeenCalledWith("/staff/roles");
  });

  it("starts a copy from the other role", () => {
    show({ copyOf: cashier });
    expect(screen.getByLabelText(/^name/i)).toHaveValue("Cashier (copy)");
    expect(box("Take deposits")).toBeChecked();
    expect(screen.queryByRole("button", { name: "Delete role" })).not.toBeInTheDocument();
  });

  it("renames a role and shows the API's reason when refused", async () => {
    patchRole.mockResolvedValue({ error: { detail: "There is already a role with this name" } });
    show({ role: cashier });
    const name = screen.getByLabelText(/^name/i);
    await userEvent.clear(name);
    await userEvent.type(name, "Manager");
    await userEvent.click(screen.getByRole("button", { name: "Save role" }));
    expect(await screen.findByText(/already a role with this name/i)).toBeInTheDocument();
    expect(patchRole).toHaveBeenCalledWith("r1", expect.objectContaining({ name: "Manager" }));
  });

  it("deletes only a role nobody holds", async () => {
    deleteRole.mockResolvedValue({});
    const { unmount } = show({ role: { ...cashier, holders: 2 } });
    expect(screen.getByRole("button", { name: "Delete role" })).toBeDisabled();
    unmount();
    show({ role: cashier });
    await userEvent.click(screen.getByRole("button", { name: "Delete role" }));
    await userEvent.click(screen.getAllByRole("button", { name: "Delete role" }).at(-1)!);
    await waitFor(() => expect(deleteRole).toHaveBeenCalledWith("r1"));
    expect(push).toHaveBeenCalledWith("/staff/roles");
  });

  it("offers only what the person may give, and nothing to someone who may only look", () => {
    const { unmount } = show({ mayGive: ["members.view", "savings.view"] });
    expect(box("See savings")).toBeEnabled();
    expect(box("Take deposits")).toBeDisabled();
    unmount();
    show({ role: cashier, canEdit: false });
    expect(box("See savings")).toBeDisabled();
    expect(screen.queryByRole("button")).not.toBeInTheDocument();
  });
});

describe("ApprovalRulesForm", () => {
  it("sets the amount, and an empty field switches the rule off", async () => {
    putSettings.mockResolvedValueOnce({ data: { two_approver_amount: "750000.0000" } });
    putSettings.mockResolvedValue({ data: { two_approver_amount: null } });
    render(
      <QueryClientProvider client={new QueryClient()}>
        <ApprovalRulesForm initial={{ two_approver_amount: "500000.0000" }} />
        <Toaster />
      </QueryClientProvider>,
    );
    const amount = screen.getByLabelText(/two approvers above/i);
    await userEvent.clear(amount);
    await userEvent.type(amount, "750000");
    await userEvent.click(screen.getByRole("button", { name: /save approval rules/i }));
    await waitFor(() =>
      expect(putSettings).toHaveBeenLastCalledWith({ two_approver_amount: "750000" }),
    );
    await userEvent.clear(amount);
    await userEvent.click(screen.getByRole("button", { name: /save approval rules/i }));
    await waitFor(() =>
      expect(putSettings).toHaveBeenLastCalledWith({ two_approver_amount: null }),
    );
    expect(await screen.findByText("The two-approver rule is off")).toBeInTheDocument();
  });
});
