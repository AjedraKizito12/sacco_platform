import type { FetchClient } from "../client";

// Platform security surface. Mirrors app/platform_/security/api.py
// (prefix /platform/security): support+ reads, admin+ incident writes.
// Dependency scans are read-only here — the scan_dependencies beat is their
// only writer.

export function security(api: FetchClient) {
  return {
    /** Scan history, newest first — the first row is the latest scan. */
    listDependencyScans: (query?: { ecosystem?: string; limit?: number }) =>
      api.GET("/platform/security/dependencies" as never, {
        params: { query },
      } as never),
    listIncidents: (query?: { status?: string }) =>
      api.GET("/platform/security/incidents" as never, { params: { query } } as never),
    getIncident: (id: string) =>
      api.GET("/platform/security/incidents/{incident_id}" as never, {
        params: { path: { incident_id: id } },
      } as never),
    createIncident: (body: {
      title: string;
      severity: string;
      description: string;
      detected_at: string;
    }) => api.POST("/platform/security/incidents" as never, { body } as never),
    updateIncident: (
      id: string,
      body: { status?: string; description?: string; resolved_at?: string },
    ) =>
      api.PATCH("/platform/security/incidents/{incident_id}" as never, {
        params: { path: { incident_id: id } },
        body,
      } as never),
  } as const;
}
