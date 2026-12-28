// Shared body of the three /api/auth/*-refresh route handlers.

import { NextResponse } from "next/server";
import {
  getTenantSlugCookie,
  readRefreshCookie,
  setRefreshCookie,
} from "./cookies";

// Server-to-server: prefer the in-network host (Docker: http://api:8000),
// fall back to the public URL for local non-docker dev.
const API_BASE =
  process.env["API_INTERNAL_URL"] ??
  process.env["NEXT_PUBLIC_API_BASE_URL"] ??
  "http://localhost:8000";

interface RefreshSessionArgs {
  cookieName: Parameters<typeof readRefreshCookie>[0];
  maxAgeSeconds: number;
  /** FastAPI refresh path for this audience. */
  path: string;
  needsTenant: boolean;
}

/**
 * Trades the httpOnly refresh cookie for a new access token.
 *
 * 401 means the session is over and sends the browser to sign-in, so an API
 * outage must answer 502 instead.
 */
export async function refreshSession({
  cookieName,
  maxAgeSeconds,
  path,
  needsTenant,
}: RefreshSessionArgs): Promise<NextResponse> {
  const refreshToken = await readRefreshCookie(cookieName);
  if (!refreshToken) {
    return NextResponse.json({ error: "No refresh token" }, { status: 401 });
  }
  const headers: Record<string, string> = { "Content-Type": "application/json" };
  if (needsTenant) {
    // The slug comes from the persistence cookie: middleware skips /api.
    const slug = await getTenantSlugCookie();
    if (!slug) {
      return NextResponse.json(
        { error: "Tenant context missing" },
        { status: 401 },
      );
    }
    headers["X-Tenant-Slug"] = slug;
  }

  const unavailable = () =>
    NextResponse.json({ error: "Refresh unavailable" }, { status: 502 });
  let r: Response;
  try {
    r = await fetch(`${API_BASE}${path}`, {
      method: "POST",
      headers,
      body: JSON.stringify({ refresh_token: refreshToken }),
      cache: "no-store",
    });
  } catch {
    return unavailable();
  }
  if (r.status === 401) {
    return NextResponse.json({ error: "Refresh failed" }, { status: 401 });
  }
  if (!r.ok) return unavailable();

  const data = (await r.json()) as {
    access_token: string;
    refresh_token: string | null;
    expires_in: number;
  };
  // The API does not rotate refresh tokens and answers with null: writing that
  // to the cookie would sign the user out.
  if (data.refresh_token) {
    await setRefreshCookie({
      name: cookieName,
      value: data.refresh_token,
      maxAgeSeconds,
    });
  }
  return NextResponse.json({
    access_token: data.access_token,
    expires_in: data.expires_in,
  });
}
