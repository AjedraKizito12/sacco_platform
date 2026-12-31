// admin/apps/portal/src/__tests__/login-visitor-address.test.ts
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { POST as member } from "../../app/api/auth/member-login/route";
import { POST as platform } from "../../app/api/auth/platform-login/route";
import { POST as tenant } from "../../app/api/auth/tenant-login/route";

vi.mock("@/auth/cookies", () => ({ getTenantSlugCookie: async () => "acme" }));

const fetchMock = vi.fn();
beforeEach(() => {
  fetchMock.mockReset();
  fetchMock.mockResolvedValue(
    Response.json({ detail: "Invalid credentials" }, { status: 401 }),
  );
  vi.stubGlobal("fetch", fetchMock);
});
afterEach(() => vi.unstubAllGlobals());

async function sentHeaders(
  post: (request: Request) => Promise<Response>,
  headers: Record<string, string>,
): Promise<Headers> {
  const res = await post(
    new Request("http://localhost/api/auth/login", {
      method: "POST",
      headers,
      body: JSON.stringify({ email: "jane@example.com", password: "not-the-one" }),
    }),
  );
  expect(res.status).toBe(401);
  return new Headers((fetchMock.mock.calls[0] as [string, { headers: Record<string, string> }])[1].headers);
}

describe.each([
  ["platform", platform],
  ["tenant", tenant],
  ["member", member],
])("%s sign-in", (_name, post) => {
  it("passes the visitor's address on to the API", async () => {
    const sent = await sentHeaders(post, { "x-forwarded-for": "203.0.113.7" });
    expect(sent.get("x-forwarded-for")).toBe("203.0.113.7");
  });

  it("invents no address when there is none", async () => {
    const sent = await sentHeaders(post, {});
    expect(sent.has("x-forwarded-for")).toBe(false);
  });
});
