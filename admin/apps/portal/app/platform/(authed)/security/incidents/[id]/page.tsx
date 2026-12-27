import type { ReactNode } from "react";
import Link from "next/link";
import { notFound } from "next/navigation";
import { Card, FormattedDateTime, StatusBadge } from "@sacco/ui";
import type { PlatformUserOut, SecurityIncident } from "@sacco/schemas";
import {
  getPlatformPageContext,
  requirePlatformPermission,
} from "@/auth/server-page-context";
import { userHasPermission } from "@/auth/permissions";
import { AuditBarConnected } from "@/components/AuditBarConnected";
import { SEVERITY_LABEL } from "../_components/severity";
import { UpdateIncidentForm } from "./_components/UpdateIncidentForm";

export const metadata = { title: "Security incident" };

export default async function SecurityIncidentDetailPage({
  params,
}: {
  params: Promise<{ id: string }>;
}) {
  const { id } = await params;
  const { user, resources } = await getPlatformPageContext();
  requirePlatformPermission(user, "platform.security.incidents.read");

  const { data: incident } = await (resources.security.getIncident(id) as Promise<{
    data?: SecurityIncident;
    error?: unknown;
  }>);
  if (!incident) notFound();

  // Best-effort creator label; the users list is admin-gated, so support
  // callers fall back to the raw id.
  const { data: users } = await (resources.admin.listUsers() as Promise<{
    data?: PlatformUserOut[];
    error?: unknown;
  }>);
  const creator = (users ?? []).find((u) => u.id === incident.created_by_platform_user_id);
  const creatorLabel = creator
    ? creator.full_name.length > 0
      ? creator.full_name
      : creator.email
    : incident.created_by_platform_user_id;

  const canWrite = userHasPermission(user, "platform.security.incidents.write");

  return (
    <div className="flex flex-col gap-6">
      <Link
        href="/platform/security/incidents"
        className="text-[13px] text-[var(--text-link)]"
      >
        ← Security incidents
      </Link>
      <div className="flex flex-wrap items-center gap-3">
        <h1 className="text-[var(--text-h3)] font-semibold">{incident.title}</h1>
        <StatusBadge entity="security_incident" status={incident.status} />
      </div>

      <Card className="flex flex-col gap-3 p-6">
        <Row label="Severity" value={SEVERITY_LABEL[incident.severity]} />
        <Row label="Detected" value={<FormattedDateTime value={incident.detected_at} />} />
        <Row
          label="Resolved"
          value={
            incident.resolved_at ? (
              <FormattedDateTime value={incident.resolved_at} />
            ) : (
              <span className="text-[var(--text-tertiary)]">Not resolved</span>
            )
          }
        />
        <Row label="Logged by" value={creatorLabel} />
        <Row label="Logged" value={<FormattedDateTime value={incident.created_at} />} />
      </Card>

      <Card className="flex flex-col gap-2 p-6">
        <h2 className="text-[var(--text-h5)] font-semibold">Description</h2>
        {/* Plain text only (contract E). */}
        <p
          data-testid="incident-description"
          className="whitespace-pre-line text-[var(--text-primary)]"
        >
          {incident.description}
        </p>
      </Card>

      {canWrite ? <UpdateIncidentForm incident={incident} /> : null}

      <AuditBarConnected entityType="security_incident" entityId={incident.id} />
    </div>
  );
}

function Row({ label, value }: { label: string; value: ReactNode }) {
  return (
    <div className="flex justify-between gap-4">
      <span className="text-[var(--text-secondary)]">{label}</span>
      <span className="text-[var(--text-primary)]">{value}</span>
    </div>
  );
}
