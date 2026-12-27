import { describe, expect, it } from "vitest";

import {
  MEMBER_EXPORT_STATUS,
  SECURITY_INCIDENT_STATUS,
  resolveStatus,
} from "./status-maps";

describe("member_export status map", () => {
  it("maps ready to success and failed to danger", () => {
    expect(MEMBER_EXPORT_STATUS["ready"]?.variant).toBe("success");
    expect(MEMBER_EXPORT_STATUS["failed"]?.variant).toBe("danger");
  });

  it("resolves through the entity registry", () => {
    expect(resolveStatus("member_export", "processing")?.variant).toBe("info");
    expect(resolveStatus("member_export", "expired")?.variant).toBe("neutral");
  });

  it("returns null for an unknown status (component renders the raw fallback)", () => {
    expect(resolveStatus("member_export", "wat")).toBeNull();
  });
});

describe("security_incident status map", () => {
  it("covers exactly the four backend statuses (CHECK constraint)", () => {
    expect(Object.keys(SECURITY_INCIDENT_STATUS).sort()).toEqual(
      ["closed", "investigating", "open", "resolved"],
    );
  });

  it("maps open to danger, investigating to warning, resolved to success", () => {
    expect(resolveStatus("security_incident", "open")).toEqual({
      variant: "danger",
      label: "Open",
    });
    expect(resolveStatus("security_incident", "investigating")?.variant).toBe("warning");
    expect(resolveStatus("security_incident", "resolved")?.variant).toBe("success");
    expect(resolveStatus("security_incident", "closed")?.variant).toBe("neutral");
  });
});
