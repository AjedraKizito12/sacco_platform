import { SECURITY_INCIDENT_STATUSES, type SecurityIncident } from "@sacco/schemas";
import {
  getPlatformPageContext,
  requirePlatformPermission,
} from "@/auth/server-page-context";
import { userHasPermission } from "@/auth/permissions";
import { CreateIncidentForm } from "./_components/CreateIncidentForm";
import { IncidentsTable } from "./_components/IncidentsTable";

export const metadata = { title: "Security incidents" };

export default async function SecurityIncidentsPage({
  searchParams,
}: {
  searchParams: Promise<Record<string, string | string[] | undefined>>;
}) {
  const sp = await searchParams;
  const { user, resources } = await getPlatformPageContext();
  requirePlatformPermission(user, "platform.security.incidents.read");

  // Only a known status reaches the API (an unknown one would 422).
  const raw = typeof sp["f_status"] === "string" ? sp["f_status"] : undefined;
  const status = (SECURITY_INCIDENT_STATUSES as readonly string[]).includes(raw ?? "")
    ? raw
    : undefined;

  const { data } = await (resources.security.listIncidents(
    status ? { status } : undefined,
  ) as Promise<{ data?: SecurityIncident[]; error?: unknown }>);

  const canWrite = userHasPermission(user, "platform.security.incidents.write");

  return (
    <div className="flex flex-col gap-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h1 className="text-[var(--text-h3)] font-semibold">Security incidents</h1>
        {canWrite ? <CreateIncidentForm /> : null}
      </div>
      <IncidentsTable incidents={data ?? []} loadError={data === undefined} />
    </div>
  );
}
