import { describe, expect, it } from "vitest";
import {
  tenantUserCreateSchema,
  tenantUserPatchSchema,
  staffRolesLabel,
} from "../tenant-users";

describe("tenant-user schemas", () => {
  it("create requires a valid email and non-empty name", () => {
    expect(tenantUserCreateSchema.safeParse({ email: "x", full_name: "A" }).success).toBe(false);
    expect(
      tenantUserCreateSchema.safeParse({ email: "a@b.co", full_name: "Ada", is_admin: true })
        .success,
    ).toBe(true);
  });
  it("patch accepts a partial body", () => {
    expect(tenantUserPatchSchema.safeParse({ is_active: false }).success).toBe(true);
  });
  it("names everything a person is", () => {
    const roles = [{ id: "1", name: "Manager" }, { id: "2", name: "Cashier" }];
    expect(staffRolesLabel({ is_admin: true, roles })).toBe("Admin, Manager, Cashier");
    expect(staffRolesLabel({ is_admin: true })).toBe("Admin");
    expect(staffRolesLabel({ is_admin: false, roles: [] })).toBe("No role");
  });
});
