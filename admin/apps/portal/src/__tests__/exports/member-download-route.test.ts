import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const getServerAccessToken = vi.fn();
const getServerTenantSlug = vi.fn();
vi.mock("@/auth/server-helpers", () => ({
  getServerAccessToken: (...a: unknown[]) => getServerAccessToken(...a),
  getServerTenantSlug: (...a: unknown[]) => getServerTenantSlug(...a),
}));

const fetchMock = vi.fn();
beforeEach(() => {
  vi.clearAllMocks();
  vi.stubGlobal("fetch", fetchMock);
});
afterEach(() => vi.unstubAllGlobals());

const ctx = (id: string) => ({ params: Promise.resolve({ id }) });

describe("GET /api/member/exports/[id]/download", () => {
  it("401s without a member session", async () => {
    getServerAccessToken.mockResolvedValue({ accessToken: null });
    getServerTenantSlug.mockResolvedValue("alpha");
    const { GET } = await import(
      "../../../app/api/member/exports/[id]/download/route"
    );
    const res = await GET(
      new Request("http://localhost/api/member/exports/x/download"),
      ctx("x"),
    );
    expect(res.status).toBe(401);
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("uses the member token and hits the member endpoint", async () => {
    getServerAccessToken.mockResolvedValue({ accessToken: "member-access" });
    getServerTenantSlug.mockResolvedValue("alpha");
    fetchMock.mockResolvedValue({
      ok: true,
      status: 200,
      arrayBuffer: async () => new Uint8Array([1]).buffer,
      headers: new Headers({
        "content-type": "application/pdf",
        "content-disposition": 'attachment; filename="full_record.pdf"',
      }),
    });
    const { GET } = await import(
      "../../../app/api/member/exports/[id]/download/route"
    );
    const res = await GET(
      new Request("http://localhost/api/member/exports/abc/download"),
      ctx("abc"),
    );
    expect(res.status).toBe(200);
    expect(res.headers.get("content-type")).toBe("application/pdf");
    const [url, opts] = fetchMock.mock.calls[0] as [
      string,
      { headers: Record<string, string> },
    ];
    expect(url).toContain("/member/exports/abc/download");
    expect(getServerAccessToken).toHaveBeenCalledWith("member");
    expect(opts.headers["Authorization"]).toBe("Bearer member-access");
  });

  it("passes upstream 404 through (cross-member scoping lives in the API)", async () => {
    getServerAccessToken.mockResolvedValue({ accessToken: "t" });
    getServerTenantSlug.mockResolvedValue("alpha");
    fetchMock.mockResolvedValue({
      ok: false,
      status: 404,
      arrayBuffer: async () => new ArrayBuffer(0),
      headers: new Headers(),
    });
    const { GET } = await import(
      "../../../app/api/member/exports/[id]/download/route"
    );
    const res = await GET(
      new Request("http://localhost/api/member/exports/abc/download"),
      ctx("abc"),
    );
    expect(res.status).toBe(404);
  });
});
