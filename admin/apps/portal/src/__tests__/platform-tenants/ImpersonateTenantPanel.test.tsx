import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { Toaster, toast } from "@sacco/ui";
import type { SupportAccessRequestOut, TenantOut } from "@sacco/schemas";

const refresh = vi.fn();
vi.mock("next/navigation", () => ({ useRouter: () => ({ refresh }) }));

const requestImp = vi.fn();
const cancelRequest = vi.fn();
vi.mock("@/auth/use-auth", () => ({
  useAuth: () => ({ resources: { impersonations: { request: requestImp, cancelRequest } } }),
}));

const assign = vi.fn();
vi.stubGlobal("location", { assign: assign } as unknown as Location);
const fetchMock = vi.fn();

import { ImpersonateTenantPanel } from "../../../app/platform/(authed)/tenants/[id]/impersonate/_components/ImpersonateTenantPanel";

const tenant: TenantOut = {
  id: "t1", slug: "alpha", schema_name: "tenant_alpha", name: "Alpha SACCO",
  status: "active", is_active: true, provisioning_state: null,
  failed_step: null, failure_reason: null, provisioning_started_at: null,
  provisioning_completed_at: "2026-06-01T00:00:00Z", seed_version: 1, lifecycle_state: "active", cancelled_at: null, read_only_at: null, archived_at: null, hard_deleted_at: null, retention_hold_until: null, archive_storage_key: null, archive_size_bytes: null, archive_checksum: null,
  created_at: "2026-06-01T00:00:00Z", updated_at: "2026-06-01T00:00:00Z",
};

const waiting: SupportAccessRequestOut = {
  id: "q1", tenant_id: "t1", reason: "Investigating a posting discrepancy", status: "pending",
  requested_at: "2026-06-13T12:00:00Z", expires_at: "2026-06-14T12:00:00Z",
  decided_at: null, impersonation_id: null,
};

function renderPanel(
  active: Array<{ id: string; expires_at: string }> = [],
  latest: SupportAccessRequestOut | null = null,
) {
  const qc = new QueryClient({ defaultOptions: { mutations: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <ImpersonateTenantPanel tenant={tenant} activeForTenant={active} latestRequest={latest} />
      <Toaster />
    </QueryClientProvider>,
  );
}

describe("ImpersonateTenantPanel", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    toast.dismiss();
    vi.stubGlobal("fetch", fetchMock);
  });

  it("rejects a short reason and does not submit", async () => {
    renderPanel();
    await userEvent.type(screen.getByLabelText(/reason/i), "debug");
    await userEvent.click(screen.getByRole("button", { name: /ask for access/i }));
    expect(await screen.findByText(/at least 10 characters/i)).toBeInTheDocument();
    expect(requestImp).not.toHaveBeenCalled();
  });

  it("asks the SACCO's admin for access", async () => {
    requestImp.mockResolvedValue({ data: waiting, error: undefined });
    renderPanel();
    await userEvent.type(screen.getByLabelText(/reason/i), "Investigating a posting discrepancy");
    await userEvent.click(screen.getByRole("button", { name: /ask for access/i }));
    await waitFor(() =>
      expect(requestImp).toHaveBeenCalledWith({
        tenant_id: "t1",
        reason: "Investigating a posting discrepancy",
      }),
    );
    await waitFor(() => expect(refresh).toHaveBeenCalled());
  });

  it("while a request waits, offers to withdraw it instead of asking again", async () => {
    cancelRequest.mockResolvedValue({ data: {}, error: undefined });
    renderPanel([], waiting);
    expect(screen.getByText(/waiting for Alpha SACCO/i)).toBeInTheDocument();
    expect(screen.queryByLabelText(/reason/i)).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: /withdraw request/i }));
    await waitFor(() => expect(cancelRequest).toHaveBeenCalledWith("q1"));
  });

  it("says when the SACCO refused, and allows a new request", () => {
    renderPanel([], { ...waiting, status: "rejected", decided_at: "2026-06-13T12:10:00Z" });
    expect(screen.getByText("Refused")).toBeInTheDocument();
    expect(screen.getByLabelText(/reason/i)).toBeInTheDocument();
  });

  it("enters an approved session: activates then navigates to tenant context", async () => {
    fetchMock.mockResolvedValue({
      ok: true,
      status: 200,
      json: async () => ({ access_token: "ta", expires_in: 900, tenant_slug: "alpha" }),
    });
    renderPanel([{ id: "imp1", expires_at: "2026-06-13T12:30:00Z" }]);
    await userEvent.click(screen.getByRole("button", { name: /open sacco/i }));
    await waitFor(() =>
      expect(fetchMock).toHaveBeenCalledWith(
        "/api/impersonation/activate",
        expect.objectContaining({ method: "POST" }),
      ),
    );
    await waitFor(() => expect(assign).toHaveBeenCalledWith("/"));
  });

  it("toasts when entering a session fails (e.g. expired)", async () => {
    fetchMock.mockResolvedValue({ ok: false, status: 410, json: async () => ({ detail: "session expired" }) });
    renderPanel([{ id: "imp1", expires_at: "2026-06-13T12:30:00Z" }]);
    await userEvent.click(screen.getByRole("button", { name: /open sacco/i }));
    expect(await screen.findByText(/session expired/i)).toBeInTheDocument();
    expect(assign).not.toHaveBeenCalled();
  });
});
