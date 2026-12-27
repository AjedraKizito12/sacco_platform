import { describe, expect, it } from "vitest";
import { queryKeys } from "../query-keys";

describe("security query keys", () => {
  it("nest under a common root", () => {
    expect(queryKeys.security.root()).toEqual(["security"]);
    expect(queryKeys.security.dependencyScans()).toEqual(["security", "dependencyScans", {}]);
    expect(queryKeys.security.incidents({ status: "open" })).toEqual([
      "security",
      "incidents",
      { status: "open" },
    ]);
  });

  it("incident detail shares the incidents prefix so one invalidation refreshes both", () => {
    const detail = queryKeys.security.incidentDetail("i-1");
    expect(detail).toEqual(["security", "incidents", "detail", "i-1"]);
    expect(detail.slice(0, 2)).toEqual(queryKeys.security.incidents().slice(0, 2));
  });
});
