import { describe, expect, it } from "vitest";

import { MEMBER_EXPORT_STATUS, resolveStatus } from "./status-maps";

describe("member_export status map", () => {
  it("maps ready to success and failed to danger", () => {
    expect(MEMBER_EXPORT_STATUS.ready?.variant).toBe("success");
    expect(MEMBER_EXPORT_STATUS.failed?.variant).toBe("danger");
  });

  it("resolves through the entity registry", () => {
    expect(resolveStatus("member_export", "processing")?.variant).toBe("info");
    expect(resolveStatus("member_export", "expired")?.variant).toBe("neutral");
  });

  it("returns null for an unknown status (component renders the raw fallback)", () => {
    expect(resolveStatus("member_export", "wat")).toBeNull();
  });
});
