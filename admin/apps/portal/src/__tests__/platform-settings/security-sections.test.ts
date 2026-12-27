import { describe, expect, it } from "vitest";
import { visibleSecuritySections } from "../../../app/platform/(authed)/settings/security/_components/security-sections";

const user = (role: "support" | "finance" | "admin" | "superuser") => ({
  id: role,
  email: `${role}@test.example`,
  full_name: role,
  is_active: true,
  is_superuser: role === "superuser",
  role,
});

describe("visibleSecuritySections", () => {
  it("superuser sees signing keys and dependency scans", () => {
    expect(visibleSecuritySections(user("superuser"))).toEqual({ jwtKeys: true, dependencies: true });
  });

  it.each(["admin", "finance", "support"] as const)(
    "%s sees dependency scans but not signing keys",
    (role) => {
      expect(visibleSecuritySections(user(role))).toEqual({ jwtKeys: false, dependencies: true });
    },
  );

  it("no user sees nothing", () => {
    expect(visibleSecuritySections(null)).toEqual({ jwtKeys: false, dependencies: false });
  });
});
