import { NextResponse } from "next/server";

import { getServerAccessToken, getServerTenantSlug } from "@/auth/server-helpers";

const API_BASE =
  process.env["API_INTERNAL_URL"] ??
  process.env["NEXT_PUBLIC_API_BASE_URL"] ??
  "http://localhost:8000";

// Member download proxy: member Bearer token stays server-side. The backend
// scopes /member/exports/{id} to the current member (cross-member → 404).
export async function GET(
  _request: Request,
  ctx: { params: Promise<{ id: string }> },
): Promise<NextResponse> {
  const { id } = await ctx.params;
  const slug = await getServerTenantSlug();
  const { accessToken } = await getServerAccessToken("member");
  if (!slug || !accessToken) {
    return NextResponse.json({ error: "No member session" }, { status: 401 });
  }

  const upstream = await fetch(`${API_BASE}/member/exports/${id}/download`, {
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
