import { getTenantSlugCookie } from "@/auth/cookies";

/**
 * Headers for the password-reset proxies, or null when a SACCO is needed but
 * unknown.
 *
 * Middleware skips /api routes, so the slug comes from the form (the emailed
 * link's ?tenant=) and falls back to the sacco_tenant_slug cookie. The
 * visitor's X-Forwarded-For is passed on because the API rate-limits resets
 * per IP; without it every portal user would share the portal's own address.
 */
export async function resetProxyHeaders(
  request: Request,
  { tenantScoped }: { tenantScoped: boolean },
): Promise<Record<string, string> | null> {
  const headers: Record<string, string> = { "Content-Type": "application/json" };
  const forwardedFor = request.headers.get("x-forwarded-for");
  if (forwardedFor) headers["X-Forwarded-For"] = forwardedFor;
  if (tenantScoped) {
    const slug =
      request.headers.get("x-sacco-tenant-slug") ?? (await getTenantSlugCookie());
    if (!slug) return null;
    headers["X-Tenant-Slug"] = slug;
  }
  return headers;
}
