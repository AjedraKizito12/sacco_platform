"use client";

import type { TenantContext, TokenStore } from "@sacco/api-client";
import { create } from "zustand";

type AuthContext = "platform" | "tenant" | "member";

interface AuthState {
  accessToken: string | null;
  tenantSlug: string | null;
  authContext: AuthContext;
  setAccessToken(token: string | null): void;
  setTenantSlug(slug: string | null): void;
  setAuthContext(ctx: AuthContext): void;
}

export const useAuthStore = create<AuthState>((set) => ({
  accessToken: null,
  tenantSlug: null,
  authContext: "platform",
  setAccessToken: (token) => set({ accessToken: token }),
  setTenantSlug: (slug) => set({ tenantSlug: slug }),
  setAuthContext: (ctx) => set({ authContext: ctx }),
}));

const AUTH_PATHS = {
  platform: { refresh: "/api/auth/platform-refresh", login: "/platform/login" },
  tenant: { refresh: "/api/auth/tenant-refresh", login: "/login" },
  member: { refresh: "/api/auth/member-refresh", login: "/member/login" },
} as const;

/** Browser only: the refresh routes live on the portal's own origin. */
export class CookieBackedTokenStore implements TokenStore {
  readonly #navigate: (url: string) => void;

  constructor(
    navigate: (url: string) => void = (url) => window.location.assign(url),
  ) {
    this.#navigate = navigate;
  }

  getAccessToken(): string | null {
    return useAuthStore.getState().accessToken;
  }
  setAccessToken(token: string | null): void {
    useAuthStore.getState().setAccessToken(token);
  }
  getRefreshEndpoint(): string {
    const { refresh } = AUTH_PATHS[useAuthStore.getState().authContext];
    return `${window.location.origin}${refresh}`;
  }
  /** Same destination and `next` parameter as the middleware's redirect. */
  onSessionExpired(): void {
    const { login } = AUTH_PATHS[useAuthStore.getState().authContext];
    const { pathname } = window.location;
    if (pathname === login) return;
    this.#navigate(`${login}?next=${encodeURIComponent(pathname)}`);
  }
  /**
   * Always returns null — refresh token lives in an httpOnly cookie. The
   * api-client's refresh middleware (sub-plan 05, amended in sub-plan 07
   * Task 1) sees null and uses credentials:include with no body.
   */
  getRefreshToken(): null {
    return null;
  }
}

export class ClientTenantContext implements TenantContext {
  getSlug(): string | null {
    return useAuthStore.getState().tenantSlug;
  }
}
