import { NextResponse } from "next/server";

import { getServerAccessToken, getServerTenantSlug } from "@/auth/server-helpers";

// Server-to-server: prefer the in-network host (Docker: http://api:8000),
// fall back to the public URL for local non-docker dev.
const API_BASE =
  process.env["API_INTERNAL_URL"] ??
  process.env["NEXT_PUBLIC_API_BASE_URL"] ??
  "http://localhost:8000";

// Operator download proxy: keeps the tenant Bearer token server-side and
// streams the stored export bytes back with the upstream Content-Type +
// Content-Disposition (pdf/xlsx/csv — never guessed here).
export async function GET(
  _request: Request,
  ctx: { params: Promise<{ id: string }> },
): Promise<NextResponse> {
  const { id } = await ctx.params;
  const slug = await getServerTenantSlug();
  const { accessToken } = await getServerAccessToken("tenant");
  if (!slug || !accessToken) {
    return NextResponse.json({ error: "No operator session" }, { status: 401 });
  }

  const upstream = await fetch(`${API_BASE}/exports/${id}/download`, {
    headers: { Authorization: `Bearer ${accessToken}`, "X-Tenant-Slug": slug },
    cache: "no-store",
  });
  if (!upstream.ok) {
    return NextResponse.json(
      { error: "Export not available" },
      { status: upstream.status },
    );
  }

  const body = await upstream.arrayBuffer();
  const headers: Record<string, string> = {
    "Content-Type":
      upstream.headers.get("content-type") ?? "application/octet-stream",
  };
  const disposition = upstream.headers.get("content-disposition");
  if (disposition) headers["Content-Disposition"] = disposition;
  return new NextResponse(body, { status: 200, headers });
}
