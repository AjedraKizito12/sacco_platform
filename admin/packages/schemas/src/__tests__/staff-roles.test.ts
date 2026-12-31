import { describe, expect, it } from "vitest";
import { approvalSettingsSchema } from "../approvals";
import { staffRoleFormSchema, withNeeded, type StaffPermissionAreaOut } from "../staff-roles";

const perm = (key: string, needs: string[] = []) =>
  ({ key, label: key, kind: "work", needs, admin_only: false, held_by_admin: false }) as const;
const areas: StaffPermissionAreaOut[] = [
  { key: "a", label: "A", permissions: [perm("a.view"), perm("a.do", ["a.view", "b.view"])] },
  { key: "b", label: "B", permissions: [perm("b.view", ["a.view"])] },
];

describe("staff roles", () => {
  it("adds what a permission needs, even in a circle", () => {
    expect(withNeeded(["a.do"], areas).sort()).toEqual(["a.do", "a.view", "b.view"]);
    expect(withNeeded(["unknown"], areas)).toEqual(["unknown"]);
  });
  it("wants a name", () => {
    const role = { name: "  ", description: "", permissions: [] };
    expect(staffRoleFormSchema.safeParse(role).success).toBe(false);
    expect(staffRoleFormSchema.safeParse({ ...role, name: "Teller" }).success).toBe(true);
  });
  it("takes an amount or nothing for the two-approver rule", () => {
    const ok = (v: string) => approvalSettingsSchema.safeParse({ two_approver_amount: v }).success;
    expect([ok(""), ok("500000"), ok("0"), ok("1.5")]).toEqual([true, true, true, true]);
    expect([ok("-1"), ok("abc"), ok("1.23456")]).toEqual([false, false, false]);
  });
});
