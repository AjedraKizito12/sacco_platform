import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const getTenantSlugCookie = vi.fn();
vi.mock("@/auth/cookies", () => ({
  getTenantSlugCookie: (...a: unknown[]) => getTenantSlugCookie(...a),
}));

const fetchMock = vi.fn();
beforeEach(() => {
  vi.clearAllMocks();
  vi.stubGlobal("fetch", fetchMock);
  fetchMock.mockResolvedValue({ status: 204 });
  getTenantSlugCookie.mockResolvedValue(null);
});
afterEach(() => vi.unstubAllGlobals());

const confirmBody = {
  token: "payload.signature",
  new_password: "a-brand-new-password",
  confirm_password: "a-brand-new-password",
};

function req(body: unknown, headers: Record<string, string> = {}): Request {
  return new Request("http://localhost/api/auth/x", {
    method: "POST",
    headers: { "Content-Type": "application/json", ...headers },
    body: JSON.stringify(body),
  });
}

function sent(): { url: string; headers: Record<string, string>; body: unknown } {
  const [url, init] = fetchMock.mock.calls[0] as [
    string,
    { headers: Record<string, string>; body: string },
  ];
  return { url, headers: init.headers, body: JSON.parse(init.body) };
}

describe("password reset proxies", () => {
  it("member confirm prefers the link's SACCO over a stale cookie", async () => {
    getTenantSlugCookie.mockResolvedValue("other");
    const { POST } = await import("../../app/api/auth/member-reset-password/route");
    const res = await POST(
      req(confirmBody, { "x-sacco-tenant-slug": "acme", "x-forwarded-for": "203.0.113.9" }),
    );
    expect(res.status).toBe(204);
    expect(sent().url).toContain("/member/auth/password-reset/confirm");
    expect(sent().headers["X-Tenant-Slug"]).toBe("acme");
    expect(sent().headers["X-Forwarded-For"]).toBe("203.0.113.9");
    expect(sent().body).toEqual({
      token: confirmBody.token,
      new_password: confirmBody.new_password,
    });
  });

  it("tenant request falls back to the slug cookie", async () => {
    getTenantSlugCookie.mockResolvedValue("acme");
    const { POST } = await import("../../app/api/auth/tenant-forgot-password/route");
    expect((await POST(req({ email: "a@example.com" }))).status).toBe(204);
    expect(sent().headers["X-Tenant-Slug"]).toBe("acme");
  });

  it("rejects a member request with no SACCO", async () => {
    const { POST } = await import("../../app/api/auth/member-forgot-password/route");
    expect((await POST(req({ email: "a@example.com" }))).status).toBe(400);
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("platform confirm needs no SACCO", async () => {
    const { POST } = await import("../../app/api/auth/platform-reset-password/route");
    expect((await POST(req(confirmBody))).status).toBe(204);
    expect(sent().headers["X-Tenant-Slug"]).toBeUndefined();
  });
});
