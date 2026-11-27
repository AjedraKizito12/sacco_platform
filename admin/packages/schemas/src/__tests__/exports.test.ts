import { describe, expect, it } from "vitest";

import {
  EXPORT_FORMATS,
  EXPORT_TYPES,
  exportRequestSchema,
} from "../exports";

describe("exportRequestSchema", () => {
  it("accepts a valid request with no range", () => {
    const r = exportRequestSchema.safeParse({
      export_type: "full_record",
      format: "csv",
    });
    expect(r.success).toBe(true);
  });

  it("accepts a valid inclusive range", () => {
    const r = exportRequestSchema.safeParse({
      export_type: "savings_statement",
      format: "pdf",
      from_date: "2026-01-01",
      to_date: "2026-03-31",
    });
    expect(r.success).toBe(true);
  });

  it("rejects from_date after to_date on the to_date path", () => {
    const r = exportRequestSchema.safeParse({
      export_type: "full_record",
      format: "xlsx",
      from_date: "2026-02-01",
      to_date: "2026-01-01",
    });
    expect(r.success).toBe(false);
    if (!r.success) {
      expect(r.error.issues[0]?.path).toEqual(["to_date"]);
    }
  });

  it("rejects an unknown export_type / format", () => {
    expect(
      exportRequestSchema.safeParse({ export_type: "nope", format: "csv" }).success,
    ).toBe(false);
    expect(
      exportRequestSchema.safeParse({ export_type: "full_record", format: "docx" })
        .success,
    ).toBe(false);
  });

  it("enumerates the four types and three formats", () => {
    expect(EXPORT_TYPES).toHaveLength(4);
    expect(EXPORT_FORMATS).toEqual(["pdf", "xlsx", "csv"]);
  });
});
