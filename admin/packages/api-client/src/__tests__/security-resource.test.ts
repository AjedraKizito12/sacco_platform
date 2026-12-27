import { describe, expect, it, vi } from "vitest";
import { security } from "../resources/security";

function fakeApi() {
  return { GET: vi.fn(), POST: vi.fn(), PATCH: vi.fn() };
}

describe("security resource", () => {
  it("listDependencyScans hits GET /platform/security/dependencies", () => {
    const api = fakeApi();
    security(api as never).listDependencyScans({ ecosystem: "python", limit: 5 });
    expect(api.GET).toHaveBeenCalledWith(
      "/platform/security/dependencies",
      expect.objectContaining({ params: { query: { ecosystem: "python", limit: 5 } } }),
    );
  });

  it("listIncidents passes the status filter", () => {
    const api = fakeApi();
    security(api as never).listIncidents({ status: "open" });
    expect(api.GET).toHaveBeenCalledWith(
      "/platform/security/incidents",
      expect.objectContaining({ params: { query: { status: "open" } } }),
    );
  });

  it("getIncident fills the path param", () => {
    const api = fakeApi();
    security(api as never).getIncident("i-1");
    expect(api.GET).toHaveBeenCalledWith(
      "/platform/security/incidents/{incident_id}",
      expect.objectContaining({ params: { path: { incident_id: "i-1" } } }),
    );
  });

  it("createIncident POSTs the body", () => {
    const api = fakeApi();
    const body = {
      title: "t",
      severity: "low",
      description: "d",
      detected_at: "2026-01-01T00:00:00Z",
    };
    security(api as never).createIncident(body);
    expect(api.POST).toHaveBeenCalledWith("/platform/security/incidents", { body });
  });

  it("updateIncident PATCHes the path + body", () => {
    const api = fakeApi();
    security(api as never).updateIncident("i-1", { status: "resolved" });
    expect(api.PATCH).toHaveBeenCalledWith("/platform/security/incidents/{incident_id}", {
      params: { path: { incident_id: "i-1" } },
      body: { status: "resolved" },
    });
  });
});
