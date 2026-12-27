import { describe, expect, it } from "vitest";

import {
  SECURITY_INCIDENT_SEVERITIES,
  SECURITY_INCIDENT_STATUSES,
  securityIncidentCreateSchema,
  securityIncidentUpdateSchema,
} from "../security";

const valid = {
  title: "Leaked API key in CI logs",
  severity: "high",
  description: "Rotated within the hour.",
  detected_at: "2026-01-01T00:00:00Z",
};

describe("securityIncidentCreateSchema", () => {
  it("accepts a valid incident", () => {
    expect(securityIncidentCreateSchema.safeParse(valid).success).toBe(true);
  });

  it("accepts an offset timestamp", () => {
    const r = securityIncidentCreateSchema.safeParse({
      ...valid,
      detected_at: "2026-01-01T03:00:00+03:00",
    });
    expect(r.success).toBe(true);
  });

  it("rejects an unknown severity", () => {
    const r = securityIncidentCreateSchema.safeParse({ ...valid, severity: "catastrophic" });
    expect(r.success).toBe(false);
    if (!r.success) expect(r.error.issues[0]?.path).toEqual(["severity"]);
  });

  it("requires detected_at", () => {
    const { detected_at: _omit, ...rest } = valid;
    const r = securityIncidentCreateSchema.safeParse(rest);
    expect(r.success).toBe(false);
    if (!r.success) expect(r.error.issues[0]?.path).toEqual(["detected_at"]);
  });

  it("rejects a non-ISO detected_at", () => {
    expect(
      securityIncidentCreateSchema.safeParse({ ...valid, detected_at: "yesterday" }).success,
    ).toBe(false);
  });

  it("rejects blank title / description", () => {
    expect(securityIncidentCreateSchema.safeParse({ ...valid, title: "   " }).success).toBe(
      false,
    );
    expect(securityIncidentCreateSchema.safeParse({ ...valid, description: "" }).success).toBe(
      false,
    );
  });
});

describe("securityIncidentUpdateSchema", () => {
  it("accepts a status-only change", () => {
    expect(securityIncidentUpdateSchema.safeParse({ status: "investigating" }).success).toBe(
      true,
    );
  });

  it("rejects an unknown status", () => {
    expect(securityIncidentUpdateSchema.safeParse({ status: "done" }).success).toBe(false);
  });

  it("rejects an empty patch", () => {
    expect(securityIncidentUpdateSchema.safeParse({}).success).toBe(false);
  });
});

describe("enum tuples mirror the backend check constraints", () => {
  it("severities", () => {
    expect(SECURITY_INCIDENT_SEVERITIES).toEqual(["low", "medium", "high", "critical"]);
  });
  it("statuses", () => {
    expect(SECURITY_INCIDENT_STATUSES).toEqual(["open", "investigating", "resolved", "closed"]);
  });
});
