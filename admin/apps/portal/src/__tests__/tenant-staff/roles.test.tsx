import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

const redirect = vi.fn((url: string) => {
  throw new Error(`REDIRECT:${url}`);
});
vi.mock("next/navigation", () => ({
  redirect: (u: string) => redirect(u),
  usePathname: () => "/",
}));
vi.mock("@/auth/server-helpers", () => ({}));

import { PortalUserProvider } from "@/auth/portal-user-context";
import { SACCO_ADMIN, userHasPermission, type CurrentUserShape } from "@/auth/permissions";
import { requireSaccoAdmin } from "@/auth/server-page-context";
import { navActions } from "@/components/search/nav-actions";
import { SidebarNav } from "@/components/shell/SidebarNav";
import { navForVariant } from "@/components/shell/nav-config";

// The SACCO's /auth/me carries is_admin and no platform role.
const person = (is_admin: boolean) =>
  ({ id: "u1", email: "a@b.co", full_name: "Ada", is_active: true, is_admin }) as CurrentUserShape;

const ADMIN_ONLY = [
  "/staff",
  "/support-access",
  "/organization/kyc",
  "/organization/member-kyc-requirements",
];

describe("SACCO roles in the portal", () => {
  it("only the SACCO admin holds the admin permission", () => {
    expect(userHasPermission(person(true), SACCO_ADMIN)).toBe(true);
    expect(userHasPermission(person(false), SACCO_ADMIN)).toBe(false);
    expect(userHasPermission(null, SACCO_ADMIN)).toBe(false);
  });

  it("a SACCO admin gains nothing on the platform side", () => {
    expect(userHasPermission(person(true), "platform.tenants.write")).toBe(false);
  });

  it("sends an account manager away from admin pages", () => {
    expect(() => requireSaccoAdmin(person(false))).toThrow("REDIRECT:/permission-denied");
    expect(() => requireSaccoAdmin(person(true))).not.toThrow();
  });

  it.each([true, false])("menu matches the role (admin: %s)", (isAdmin) => {
    render(
      <PortalUserProvider user={person(isAdmin)}>
        <SidebarNav groups={navForVariant("tenant")} />
      </PortalUserProvider>,
    );
    const hrefs = screen.getAllByRole("link").map((a) => a.getAttribute("href"));
    for (const href of ADMIN_ONLY) expect(hrefs.includes(href)).toBe(isAdmin);
    expect(hrefs).toContain("/approvals");
    // A heading with nothing under it would look broken.
    expect(screen.queryByText("Administration") !== null).toBe(isAdmin);

    const urls = navActions("tenant", person(isAdmin)).map((a) => a.url);
    for (const href of ADMIN_ONLY) expect(urls.includes(href)).toBe(isAdmin);
    expect(urls).toContain("/members");
  });
});
