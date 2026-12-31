import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import type { StaffPermission } from "@sacco/schemas";

vi.mock("next/navigation", () => ({ usePathname: () => "/staff/roles" }));

import { PortalUserProvider } from "@/auth/portal-user-context";
import { staffCan, userHasPermission, type CurrentUserShape } from "@/auth/permissions";
import { AppShellSidebar } from "@/components/AppShellSidebar";
import { navActions } from "@/components/search/nav-actions";
import { staffUser } from "../staff-user";

const hrefs = (user: CurrentUserShape) => {
  const { unmount } = render(
    <PortalUserProvider user={user}>
      <AppShellSidebar variant="tenant" collapsed />
    </PortalUserProvider>,
  );
  const out = screen.getAllByRole("link").map((a) => a.getAttribute("href"));
  unmount();
  return out;
};

describe("SACCO roles in the portal", () => {
  it("goes by permissions, not by who is an admin", () => {
    expect(staffCan(staffUser(["loans.view"], true), "loans.approve", "loans.view")).toBe(true);
    expect(staffCan(staffUser([], true), "loans.view")).toBe(false);
    expect(staffCan(null, "loans.view")).toBe(false);
  });

  it("gives SACCO staff nothing on the platform side", () => {
    expect(userHasPermission(staffUser(undefined, true), "platform.tenants.write")).toBe(false);
  });

  it.each<[string, StaffPermission[], string[]]>([
    ["no role", [], ["/", "/approvals", "/settings/appearance"]],
    [
      "savings only",
      ["members.view", "savings.view", "reports.savings"],
      ["/", "/members", "/savings", "/reports", "/approvals", "/settings/appearance"],
    ],
    ["books only", ["ledger.view"], ["/", "/ledger/accounts", "/approvals", "/settings/appearance"]],
  ])("shows %s only their menu", (_name, permissions, expected) => {
    expect(hrefs(staffUser(permissions))).toEqual(expected);
  });

  it("shows everything to someone who holds everything", () => {
    const all = hrefs(staffUser());
    for (const href of ["/staff", "/staff/roles", "/support-access", "/audit", "/billing"]) {
      expect(all).toContain(href);
    }
  });

  it("leaves out headings with nothing under them and reports they can't open", () => {
    render(
      <PortalUserProvider user={staffUser(["reports.loans"])}>
        <AppShellSidebar variant="tenant" />
      </PortalUserProvider>,
    );
    expect(screen.queryByText("Administration")).not.toBeInTheDocument();
    expect(screen.queryByText("Operations")).not.toBeInTheDocument();
    const urls = navActions("tenant", staffUser(["reports.loans"])).map((a) => a.url);
    expect(urls).toContain("/reports/loan-portfolio");
    expect(urls).not.toContain("/reports/trial-balance");
    expect(urls).not.toContain("/members");
  });

  it("marks only Roles as the current page on /staff/roles", () => {
    render(
      <PortalUserProvider user={staffUser(["staff.manage"])}>
        <AppShellSidebar variant="tenant" />
      </PortalUserProvider>,
    );
    expect(screen.getByRole("link", { name: "Roles" })).toHaveAttribute("aria-current", "page");
    expect(screen.getByRole("link", { name: "Staff" })).not.toHaveAttribute("aria-current");
  });
});
