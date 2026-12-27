import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { Toaster, toast } from "@sacco/ui";

const push = vi.fn();
const refresh = vi.fn();
vi.mock("next/navigation", () => ({ useRouter: () => ({ push, refresh }) }));

const createIncident = vi.fn();
vi.mock("@/auth/use-auth", () => ({
  useAuth: () => ({ resources: { security: { createIncident } } }),
}));

import { CreateIncidentForm } from "../../../app/platform/(authed)/security/incidents/_components/CreateIncidentForm";

function renderForm() {
  return render(
    <QueryClientProvider client={new QueryClient()}>
      <CreateIncidentForm />
      <Toaster />
    </QueryClientProvider>,
  );
}

async function fillValid() {
  await userEvent.click(screen.getByRole("button", { name: /log incident/i }));
  await userEvent.type(screen.getByLabelText(/title/i), "Leaked API key");
  await userEvent.type(screen.getByLabelText(/description/i), "Printed in CI log");
  const date = screen.getByLabelText(/detected on/i);
  await userEvent.type(date, "20/12/2026");
  fireEvent.blur(date);
  fireEvent.change(screen.getByLabelText(/time \(utc/i), { target: { value: "14:05" } });
}

describe("CreateIncidentForm", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    toast.dismiss();
  });

  it("opens from the Log incident button", async () => {
    renderForm();
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: /log incident/i }));
    expect(screen.getByRole("dialog")).toBeInTheDocument();
  });

  it("blocks submit until title, description and detection time are given", async () => {
    renderForm();
    await userEvent.click(screen.getByRole("button", { name: /log incident/i }));
    const dialog = screen.getByRole("dialog");
    await userEvent.click(
      Array.from(dialog.querySelectorAll("button")).find(
        (b) => b.getAttribute("type") === "submit",
      )!,
    );
    expect(await screen.findByText(/title is required/i)).toBeInTheDocument();
    expect(screen.getByText(/description is required/i)).toBeInTheDocument();
    expect(createIncident).not.toHaveBeenCalled();
  });

  it("posts a UTC ISO detected_at and opens the new incident", async () => {
    createIncident.mockResolvedValue({ data: { id: "inc-1" }, error: undefined });
    renderForm();
    await fillValid();
    const dialog = screen.getByRole("dialog");
    await userEvent.click(
      Array.from(dialog.querySelectorAll("button")).find(
        (b) => b.getAttribute("type") === "submit",
      )!,
    );
    await waitFor(() =>
      expect(createIncident).toHaveBeenCalledWith({
        title: "Leaked API key",
        severity: "medium",
        description: "Printed in CI log",
        detected_at: "2026-12-20T14:05:00Z",
      }),
    );
    await waitFor(() => expect(push).toHaveBeenCalledWith("/platform/security/incidents/inc-1"));
  });

  it("keeps the dialog open and surfaces an API error", async () => {
    createIncident.mockResolvedValue({ data: undefined, error: { detail: "Forbidden" } });
    renderForm();
    await fillValid();
    const dialog = screen.getByRole("dialog");
    await userEvent.click(
      Array.from(dialog.querySelectorAll("button")).find(
        (b) => b.getAttribute("type") === "submit",
      )!,
    );
    expect(await screen.findByText(/the incident was not logged/i)).toBeInTheDocument();
    expect(screen.getByRole("dialog")).toBeInTheDocument();
    expect(push).not.toHaveBeenCalled();
  });
});
