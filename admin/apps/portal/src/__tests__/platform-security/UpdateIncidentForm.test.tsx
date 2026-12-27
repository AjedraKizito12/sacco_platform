import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { Toaster, toast } from "@sacco/ui";
import type { SecurityIncident } from "@sacco/schemas";

const refresh = vi.fn();
vi.mock("next/navigation", () => ({ useRouter: () => ({ push: vi.fn(), refresh }) }));

const updateIncident = vi.fn();
vi.mock("@/auth/use-auth", () => ({
  useAuth: () => ({ resources: { security: { updateIncident } } }),
}));

import { UpdateIncidentForm } from "../../../app/platform/(authed)/security/incidents/[id]/_components/UpdateIncidentForm";

const INCIDENT: SecurityIncident = {
  id: "inc-1",
  title: "Leaked API key",
  severity: "high",
  status: "open",
  description: "Printed in CI log",
  detected_at: "2026-12-20T14:05:00Z",
  resolved_at: null,
  created_by_platform_user_id: "u1",
  created_at: "2026-12-20T14:10:00Z",
  updated_at: "2026-12-20T14:10:00Z",
};

function renderForm(incident = INCIDENT) {
  return render(
    <QueryClientProvider client={new QueryClient()}>
      <UpdateIncidentForm incident={incident} />
      <Toaster />
    </QueryClientProvider>,
  );
}

describe("UpdateIncidentForm", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    toast.dismiss();
  });

  it("does not call the API when nothing changed", async () => {
    renderForm();
    await userEvent.click(screen.getByRole("button", { name: /save changes/i }));
    expect(await screen.findByText(/nothing to update/i)).toBeInTheDocument();
    expect(updateIncident).not.toHaveBeenCalled();
  });

  it("sends only the changed description", async () => {
    updateIncident.mockResolvedValue({ data: INCIDENT, error: undefined });
    renderForm();
    const desc = screen.getByLabelText(/description/i);
    await userEvent.clear(desc);
    await userEvent.type(desc, "Key rotated");
    await userEvent.click(screen.getByRole("button", { name: /save changes/i }));
    await waitFor(() =>
      expect(updateIncident).toHaveBeenCalledWith("inc-1", { description: "Key rotated" }),
    );
    await waitFor(() => expect(refresh).toHaveBeenCalled());
  });

  it("sends resolved_at as UTC ISO", async () => {
    updateIncident.mockResolvedValue({ data: INCIDENT, error: undefined });
    renderForm();
    const date = screen.getByLabelText(/resolved on/i);
    await userEvent.type(date, "21/12/2026");
    fireEvent.blur(date);
    fireEvent.change(screen.getByLabelText(/time \(utc/i), { target: { value: "09:30" } });
    await userEvent.click(screen.getByRole("button", { name: /save changes/i }));
    await waitFor(() =>
      expect(updateIncident).toHaveBeenCalledWith("inc-1", {
        resolved_at: "2026-12-21T09:30:00Z",
      }),
    );
  });

  it("prefills an existing resolved_at in UTC", () => {
    renderForm({ ...INCIDENT, status: "resolved", resolved_at: "2026-12-21T09:30:00+00:00" });
    expect(screen.getByLabelText(/resolved on/i)).toHaveValue("21/12/2026");
    expect(screen.getByLabelText(/time \(utc/i)).toHaveValue("09:30");
  });
});
