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

describe("GET /api/exports/[id]/download", () => {
  it("401s without an operator session", async () => {
    getServerAccessToken.mockResolvedValue({ accessToken: null });
    getServerTenantSlug.mockResolvedValue("alpha");
    const { GET } = await import("../../../app/api/exports/[id]/download/route");
    const res = await GET(new Request("http://localhost/api/exports/x/download"), ctx("x"));
    expect(res.status).toBe(401);
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("proxies with bearer + slug and preserves content headers", async () => {
    getServerAccessToken.mockResolvedValue({ accessToken: "tenant-access" });
    getServerTenantSlug.mockResolvedValue("alpha");
    fetchMock.mockResolvedValue({
      ok: true,
      status: 200,
      arrayBuffer: async () => new Uint8Array([1, 2, 3]).buffer,
      headers: new Headers({
        "content-type": "text/csv",
        "content-disposition": 'attachment; filename="full_record.csv"',
      }),
    });
    const { GET } = await import("../../../app/api/exports/[id]/download/route");
    const res = await GET(
      new Request("http://localhost/api/exports/abc/download"),
      ctx("abc"),
    );
    expect(res.status).toBe(200);
    expect(res.headers.get("content-type")).toBe("text/csv");
    expect(res.headers.get("content-disposition")).toContain("attachment");
    const [url, opts] = fetchMock.mock.calls[0] as [
      string,
      { headers: Record<string, string> },
    ];
    expect(url).toContain("/exports/abc/download");
    expect(opts.headers["Authorization"]).toBe("Bearer tenant-access");
    expect(opts.headers["X-Tenant-Slug"]).toBe("alpha");
  });

  it("passes the upstream status through on failure", async () => {
    getServerAccessToken.mockResolvedValue({ accessToken: "t" });
    getServerTenantSlug.mockResolvedValue("alpha");
    fetchMock.mockResolvedValue({
      ok: false,
      status: 409,
      arrayBuffer: async () => new ArrayBuffer(0),
      headers: new Headers(),
    });
    const { GET } = await import("../../../app/api/exports/[id]/download/route");
    const res = await GET(
      new Request("http://localhost/api/exports/abc/download"),
      ctx("abc"),
    );
    expect(res.status).toBe(409);
  });
});
