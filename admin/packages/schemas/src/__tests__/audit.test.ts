import { describe, expect, it } from "vitest";
import { AUDIT_OPERATION_OPTIONS } from "../audit";

describe("AUDIT_OPERATION_OPTIONS", () => {
  it("lists every operation with a label", () => {
    expect(AUDIT_OPERATION_OPTIONS.map((o) => o.value)).toEqual([
      "insert",
      "update",
      "delete",
      "reverse",
      "waive",
    ]);
    expect(AUDIT_OPERATION_OPTIONS.every((o) => o.label.length > 0)).toBe(true);
  });
});
