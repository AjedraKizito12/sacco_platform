// admin/apps/portal/src/__tests__/refresh-routes.test.ts
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const jar = new Map<string, string>();
const set = vi.fn();
vi.mock("next/headers", () => ({
  cookies: async () => ({
    get: (name: string) => (jar.has(name) ? { value: jar.get(name) } : undefined),
    set: (...a: unknown[]) => set(...a),
  }),
}));

import { POST as platformPost } from "../../app/api/auth/platform-refresh/route";
import { POST as tenantPost } from "../../app/api/auth/tenant-refresh/route";
import { POST as memberPost } from "../../app/api/auth/member-refresh/route";

const fetchMock = vi.fn();
beforeEach(() => {
  vi.clearAllMocks();
  vi.stubGlobal("fetch", fetchMock);
  jar.clear();
  jar.set("sacco_tenant_slug", "acme");
});
afterEach(() => vi.unstubAllGlobals());

describe.each([
  ["platform", platformPost, "/platform/auth/refresh", undefined],
  ["tenant", tenantPost, "/auth/refresh", "acme"],
  ["member", memberPost, "/member/auth/refresh", "acme"],
] as const)("POST /api/auth/%s-refresh", (audience, POST, path, slug) => {
  const cookie = `sacco_refresh_${audience}`;

  function backend(status: number, body: unknown = {}) {
    fetchMock.mockResolvedValue(new Response(JSON.stringify(body), { status }));
  }

  it("returns the new access token and leaves the cookie alone", async () => {
    jar.set(cookie, "kept");
    // The API does not rotate refresh tokens: it answers with null.
    backend(200, { access_token: "fresh", refresh_token: null, expires_in: 900 });
    const res = await POST();
    expect(res.status).toBe(200);
    expect(await res.json()).toEqual({ access_token: "fresh", expires_in: 900 });
    expect(set).not.toHaveBeenCalled();
    const [url, init] = fetchMock.mock.calls[0] as [
      string,
      { body: string; headers: Record<string, string> },
    ];
    expect(new URL(url).pathname).toBe(path);
    expect(JSON.parse(init.body)).toEqual({ refresh_token: "kept" });
    expect(init.headers["X-Tenant-Slug"]).toBe(slug);
  });

  it("stores a rotated refresh token if the API ever sends one", async () => {
    jar.set(cookie, "old");
    backend(200, { access_token: "fresh", refresh_token: "new", expires_in: 900 });
    await POST();
    expect(set).toHaveBeenCalledWith(
      expect.objectContaining({ name: cookie, value: "new", httpOnly: true }),
    );
  });

  it("answers 401 without a cookie, or when the API refuses it", async () => {
    expect((await POST()).status).toBe(401);
    expect(fetchMock).not.toHaveBeenCalled();
    jar.set(cookie, "revoked");
    backend(401);
    expect((await POST()).status).toBe(401);
  });

  it("does not report an outage as a signed-out session", async () => {
    jar.set(cookie, "good");
    backend(503);
    expect((await POST()).status).toBe(502);
    fetchMock.mockRejectedValue(new TypeError("fetch failed"));
    expect((await POST()).status).toBe(502);
  });
});
