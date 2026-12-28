// admin/apps/portal/app/api/auth/platform-refresh/route.ts
import type { NextResponse } from "next/server";
import { PLATFORM_REFRESH_COOKIE, PLATFORM_REFRESH_MAX_AGE } from "@/auth/cookies";
import { refreshSession } from "@/auth/refresh-session";

export async function POST(): Promise<NextResponse> {
  return refreshSession({
    cookieName: PLATFORM_REFRESH_COOKIE,
    maxAgeSeconds: PLATFORM_REFRESH_MAX_AGE,
    path: "/platform/auth/refresh",
    needsTenant: false,
  });
}
