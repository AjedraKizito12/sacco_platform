import { NextResponse } from "next/server";
import { passwordResetRequestSchema } from "@sacco/schemas";
import { resetProxyHeaders } from "@/auth/reset-proxy";

// Server-to-server: prefer the in-network host (Docker: http://api:8000),
// fall back to the public URL for local non-docker dev.
const API_BASE =
  process.env["API_INTERNAL_URL"] ??
  process.env["NEXT_PUBLIC_API_BASE_URL"] ??
  "http://localhost:8000";

export async function POST(request: Request): Promise<NextResponse> {
  const body = await request.json();
  const parsed = passwordResetRequestSchema.safeParse(body);
  if (!parsed.success) {
    return NextResponse.json({ error: "Invalid request" }, { status: 400 });
  }

  const headers = await resetProxyHeaders(request, { tenantScoped: true });
  if (!headers) {
    return NextResponse.json(
      { error: "Tenant context missing" },
      { status: 400 },
    );
  }

  // Anti-enumeration: backend returns 204 regardless. We forward the status.
  const r = await fetch(`${API_BASE}/member/auth/password-reset/request`, {
    method: "POST",
    headers,
    body: JSON.stringify(parsed.data),
  });
  // 204 No Content: empty body, status pass-through.
  return new NextResponse(null, { status: r.status });
}
