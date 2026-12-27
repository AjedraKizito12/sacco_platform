import { Card } from "@sacco/ui";
import type { DependencyScan, JwtKeyOut } from "@sacco/schemas";
import {
  getPlatformPageContext,
  requirePlatformPermission,
} from "@/auth/server-page-context";
import { DependencyScansSection } from "./_components/DependencyScansSection";
import { JwtKeysTable } from "./_components/JwtKeysTable";
import { visibleSecuritySections } from "./_components/security-sections";

export const metadata = { title: "Security settings" };

type ApiResult<T> = Promise<{ data?: T; error?: unknown }>;

export default async function SecuritySettingsPage() {
  const { user, resources } = await getPlatformPageContext();
  const sections = visibleSecuritySections(user);
  if (!sections.jwtKeys && !sections.dependencies) {
    // Redirects to /permission-denied.
    requirePlatformPermission(user, "platform.security.dependencies.read");
  }

  const [keysRes, scansRes] = await Promise.all([
    sections.jwtKeys ? (resources.keys.listJwtKeys() as ApiResult<JwtKeyOut[]>) : null,
    sections.dependencies
      ? (resources.security.listDependencyScans({
          ecosystem: "python",
          limit: 30,
        }) as ApiResult<DependencyScan[]>)
      : null,
  ]);

  return (
    <div className="flex flex-col gap-6">
      <h1 className="text-[var(--text-h3)] font-semibold">Security</h1>
      {keysRes && (
        <>
          <JwtKeysTable rows={keysRes.data ?? []} />
          <Card className="p-6 text-[13px] text-[var(--text-secondary)]">
            Signing keys are rotated automatically by a scheduled job. Session TTL and
            password policy are managed via environment configuration.
          </Card>
        </>
      )}
      {scansRes && (
        <DependencyScansSection
          scans={scansRes.data ?? []}
          loadError={scansRes.data === undefined}
        />
      )}
    </div>
  );
}
