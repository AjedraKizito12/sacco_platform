// admin/apps/portal/app/api/auth/tenant-refresh/route.ts
import type { NextResponse } from "next/server";
import { TENANT_REFRESH_COOKIE, TENANT_REFRESH_MAX_AGE } from "@/auth/cookies";
import { refreshSession } from "@/auth/refresh-session";

export async function POST(): Promise<NextResponse> {
  return refreshSession({
    cookieName: TENANT_REFRESH_COOKIE,
    maxAgeSeconds: TENANT_REFRESH_MAX_AGE,
    path: "/auth/refresh",
    needsTenant: true,
  });
}
