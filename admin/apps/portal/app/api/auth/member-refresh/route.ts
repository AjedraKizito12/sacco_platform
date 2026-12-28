// admin/apps/portal/app/api/auth/member-refresh/route.ts
import type { NextResponse } from "next/server";
import { MEMBER_REFRESH_COOKIE, MEMBER_REFRESH_MAX_AGE } from "@/auth/cookies";
import { refreshSession } from "@/auth/refresh-session";

export async function POST(): Promise<NextResponse> {
  return refreshSession({
    cookieName: MEMBER_REFRESH_COOKIE,
    maxAgeSeconds: MEMBER_REFRESH_MAX_AGE,
    path: "/member/auth/refresh",
    needsTenant: true,
  });
}
