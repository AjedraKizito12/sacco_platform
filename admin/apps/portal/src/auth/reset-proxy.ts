import { getTenantSlugCookie } from "@/auth/cookies";

/**
 * The visitor's X-Forwarded-For, to pass on to the API. It limits sign-ins and
 * resets per IP and records the IP of refused ones; without this every portal
 * user would share the portal's own address.
 */
export function visitorAddress(request: Request): Record<string, string> {
  const forwardedFor = request.headers.get("x-forwarded-for");
  return forwardedFor ? { "X-Forwarded-For": forwardedFor } : {};
}

/**
 * Headers for the password-reset proxies, or null when a SACCO is needed but
 * unknown.
 *
 * Middleware skips /api routes, so the slug comes from the form (the emailed
 * link's ?tenant=) and falls back to the sacco_tenant_slug cookie.
 */
export async function resetProxyHeaders(
  request: Request,
  { tenantScoped }: { tenantScoped: boolean },
): Promise<Record<string, string> | null> {
  const headers: Record<string, string> = {
    "Content-Type": "application/json",
    ...visitorAddress(request),
  };
  if (tenantScoped) {
    const slug =
      request.headers.get("x-sacco-tenant-slug") ?? (await getTenantSlugCookie());
    if (!slug) return null;
    headers["X-Tenant-Slug"] = slug;
  }
  return headers;
}
