import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { Toaster, toast } from "@sacco/ui";

const push = vi.fn();
vi.mock("next/navigation", () => ({ useRouter: () => ({ push, refresh: vi.fn() }) }));

const createUser = vi.fn();
vi.mock("@/auth/use-auth", () => ({
  useAuth: () => ({ resources: { tenants: { createUser } } }),
}));

import { CreateTenantUserForm } from "../../../app/platform/(authed)/tenants/[id]/users/new/_components/CreateTenantUserForm";

function renderForm() {
  const qc = new QueryClient();
  return render(
    <QueryClientProvider client={qc}>
      <CreateTenantUserForm tenantId="t1" />
      <Toaster />
    </QueryClientProvider>,
  );
}

describe("CreateTenantUserForm", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    toast.dismiss();
  });

  it("rejects an invalid email without calling the API", async () => {
    renderForm();
    await userEvent.type(screen.getByLabelText(/email/i), "nope");
    await userEvent.type(screen.getByLabelText(/full name/i), "Ada");
    await userEvent.click(screen.getByRole("button", { name: /add admin/i }));
    expect(await screen.findByText(/valid email/i)).toBeInTheDocument();
    expect(createUser).not.toHaveBeenCalled();
  });

  it("says the link was emailed to the new admin", async () => {
    createUser.mockResolvedValue({
      data: { password_email_on: true },
      error: undefined,
    });
    renderForm();
    await userEvent.type(screen.getByLabelText(/email/i), "ada@sacco.test");
    await userEvent.type(screen.getByLabelText(/full name/i), "Ada Loan");
    await userEvent.click(screen.getByRole("button", { name: /add admin/i }));
    expect(await screen.findByText(/ada@sacco.test will get an email/i)).toBeInTheDocument();
    // The platform can only add admins, so there is no role to choose or send.
    expect(screen.queryByRole("checkbox")).not.toBeInTheDocument();
    expect(createUser).toHaveBeenCalledWith("t1", {
      email: "ada@sacco.test",
      full_name: "Ada Loan",
    });
  });
});
