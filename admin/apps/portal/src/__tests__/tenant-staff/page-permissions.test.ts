import { readdirSync, readFileSync } from "node:fs";
import { join, relative } from "node:path";
import { describe, expect, it } from "vitest";
import { STAFF_PERMISSIONS } from "@sacco/schemas";

const ROOT = join(process.cwd(), "app/(tenant-authed)");

// Open to anyone signed in as staff. Each shows only what the person may see.
const ANY_STAFF = new Set([
  "page.tsx",
  "approvals/page.tsx",
  "approvals/[id]/page.tsx",
  "approvals/my-submissions/page.tsx",
  "notifications/preferences/page.tsx",
  "settings/appearance/page.tsx",
]);

const pages = readdirSync(ROOT, { recursive: true, encoding: "utf8" }).filter(
  // Modal slots re-export a page that is checked itself.
  (p) => /(^|\/)page\.tsx$/.test(p) && !p.includes("@modal"),
);

describe("staff pages", () => {
  it("finds the pages", () => expect(pages.length).toBeGreaterThan(50));

  it.each(pages.filter((p) => !ANY_STAFF.has(p)))("%s names its permissions", (page) => {
    const source = readFileSync(join(ROOT, page), "utf8");
    const named = /getTenantPageContext\(([^)]*)\)/.exec(source)?.[1] ?? "";
    const keys = [...named.matchAll(/"([^"]+)"/g)].map((m) => m[1]);
    expect(keys.length, relative(process.cwd(), join(ROOT, page))).toBeGreaterThan(0);
    for (const key of keys) expect(STAFF_PERMISSIONS).toContain(key);
  });
});
