// admin/apps/portal/src/__tests__/auth-provider.test.tsx
import { render } from "@testing-library/react";
import type { ReactNode } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { AuthProvider } from "@/auth/AuthProvider";
import { CookieBackedTokenStore, useAuthStore } from "@/auth/token-store";

vi.mock("next/headers", () => ({
  cookies: async () => ({ get: () => undefined }),
  headers: async () => new Headers({ "x-sacco-tenant-slug": "acme" }),
}));
vi.mock("next/font/google", () => ({ Inter: () => ({ variable: "" }) }));

import RootLayout from "../../app/layout";

const API = "http://localhost:8000";

beforeEach(() =>
  useAuthStore.setState({ accessToken: null, tenantSlug: null, authContext: "platform" }),
);

/** The <AuthProvider> element the real root layout renders around every page. */
async function rootProviderProps(): Promise<Record<string, unknown>> {
  const find = (node: unknown): Record<string, unknown> | null => {
    if (Array.isArray(node)) {
      for (const n of node) {
        const hit = find(n);
        if (hit) return hit;
      }
      return null;
    }
    if (typeof node !== "object" || node === null || !("props" in node)) return null;
    const el = node as { type: unknown; props: Record<string, unknown> };
    return el.type === AuthProvider ? el.props : find(el.props["children"]);
  };
  const props = find(await RootLayout({ children: null }));
  if (!props) throw new Error("root layout renders no AuthProvider");
  return props;
}

function page(root: Record<string, unknown>, audience: "platform" | "tenant" | "member", token: string, child: ReactNode = null) {
  return (
    <AuthProvider {...(root as { baseUrl: string })}>
      <AuthProvider baseUrl={API} initialAccessToken={token} initialAuthContext={audience}>
        {child}
      </AuthProvider>
    </AuthProvider>
  );
}

describe("AuthProvider", () => {
  it.each(["platform", "tenant", "member"] as const)(
    "renews %s pages with their own renewal, on the portal itself",
    async (audience) => {
      render(page(await rootProviderProps(), audience, "t1"));
      expect(new CookieBackedTokenStore().getRefreshEndpoint()).toBe(
        `http://localhost/api/auth/${audience}-refresh`,
      );
    },
  );

  it("picks up the newer token when the server renders the layout again", async () => {
    const root = await rootProviderProps();
    const { rerender } = render(page(root, "member", "t1"));
    rerender(page(root, "member", "t2"));
    expect(useAuthStore.getState().accessToken).toBe("t2");
  });
});

describe("CookieBackedTokenStore.onSessionExpired", () => {
  it.each([
    ["platform", "/platform/login"],
    ["tenant", "/login"],
    ["member", "/member/login"],
  ] as const)("sends a %s user to their own sign-in page", (audience, login) => {
    window.history.pushState({}, "", "/some/page?x=1");
    useAuthStore.setState({ authContext: audience });
    const navigate = vi.fn();
    new CookieBackedTokenStore(navigate).onSessionExpired();
    expect(navigate).toHaveBeenCalledWith(`${login}?next=%2Fsome%2Fpage`);
  });

  it("stays put on the sign-in page", () => {
    window.history.pushState({}, "", "/member/login");
    useAuthStore.setState({ authContext: "member" });
    const navigate = vi.fn();
    new CookieBackedTokenStore(navigate).onSessionExpired();
    expect(navigate).not.toHaveBeenCalled();
  });
});
