import { describe, expect, it } from "vitest";

import {
  incidentCreateFormToBody,
  incidentUpdateFormToPatch,
  securityIncidentCreateFormSchema,
  securityIncidentUpdateFormSchema,
  type SecurityIncident,
} from "../security";

const createForm = {
  title: "  Leaked API key  ",
  severity: "high" as const,
  description: "Key printed in CI log",
  detected_date: "2026-12-20",
  detected_time: "14:05",
};

describe("securityIncidentCreateFormSchema", () => {
  it("accepts a date + 24h time", () => {
    expect(securityIncidentCreateFormSchema.safeParse(createForm).success).toBe(true);
  });

  it("requires a detection date and time", () => {
    expect(
      securityIncidentCreateFormSchema.safeParse({ ...createForm, detected_date: "" }).success,
    ).toBe(false);
    expect(
      securityIncidentCreateFormSchema.safeParse({ ...createForm, detected_time: "" }).success,
    ).toBe(false);
    expect(
      securityIncidentCreateFormSchema.safeParse({ ...createForm, detected_time: "25:00" })
        .success,
    ).toBe(false);
  });

  it("builds a UTC ISO body that passes the API schema", () => {
    const parsed = securityIncidentCreateFormSchema.parse(createForm);
    expect(incidentCreateFormToBody(parsed)).toEqual({
      title: "Leaked API key",
      severity: "high",
      description: "Key printed in CI log",
      detected_at: "2026-12-20T14:05:00Z",
    });
  });
});

const incident: SecurityIncident = {
  id: "i1",
  title: "Leaked API key",
  severity: "high",
  status: "open",
  description: "Key printed in CI log",
  detected_at: "2026-12-20T14:05:00Z",
  resolved_at: null,
  created_by_platform_user_id: "u1",
  created_at: "2026-12-20T14:10:00Z",
  updated_at: "2026-12-20T14:10:00Z",
};

const unchanged = {
  status: "open" as const,
  description: "Key printed in CI log",
  resolved_date: "",
  resolved_time: "",
};

describe("securityIncidentUpdateFormSchema", () => {
  it("requires resolved date and time together", () => {
    expect(
      securityIncidentUpdateFormSchema.safeParse({ ...unchanged, resolved_date: "2026-12-21" })
        .success,
    ).toBe(false);
    expect(
      securityIncidentUpdateFormSchema.safeParse({
        ...unchanged,
        resolved_date: "2026-12-21",
        resolved_time: "09:30",
      }).success,
    ).toBe(true);
  });

  it("rejects a blank description", () => {
    expect(
      securityIncidentUpdateFormSchema.safeParse({ ...unchanged, description: "   " }).success,
    ).toBe(false);
  });
});

describe("incidentUpdateFormToPatch", () => {
  it("returns null when nothing changed", () => {
    expect(incidentUpdateFormToPatch(incident, unchanged)).toBeNull();
  });

  it("sends only the changed fields", () => {
    expect(
      incidentUpdateFormToPatch(incident, { ...unchanged, status: "investigating" }),
    ).toEqual({ status: "investigating" });
  });

  it("sends resolved_at as UTC ISO when entered", () => {
    expect(
      incidentUpdateFormToPatch(incident, {
        ...unchanged,
        status: "resolved",
        resolved_date: "2026-12-21",
        resolved_time: "09:30",
      }),
    ).toEqual({ status: "resolved", resolved_at: "2026-12-21T09:30:00Z" });
  });

  it("does not resend an unchanged resolved_at", () => {
    const resolved = { ...incident, status: "resolved" as const, resolved_at: "2026-12-21T09:30:00Z" };
    expect(
      incidentUpdateFormToPatch(resolved, {
        ...unchanged,
        status: "resolved",
        resolved_date: "2026-12-21",
        resolved_time: "09:30",
      }),
    ).toBeNull();
  });
});
