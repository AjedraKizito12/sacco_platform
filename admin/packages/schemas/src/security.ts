import { z } from "zod";

// Mirrors app/platform_/security: dependency-scan telemetry (DependencyScanOut)
// and the security-incident log (SecurityIncidentOut + create/update bodies).
// The tuples match the platform.security_incidents CHECK constraints.

export const SECURITY_INCIDENT_SEVERITIES = ["low", "medium", "high", "critical"] as const;
export type SecurityIncidentSeverity = (typeof SECURITY_INCIDENT_SEVERITIES)[number];

export const SECURITY_INCIDENT_STATUSES = [
  "open",
  "investigating",
  "resolved",
  "closed",
] as const;
export type SecurityIncidentStatus = (typeof SECURITY_INCIDENT_STATUSES)[number];

// ISO-8601 with an explicit offset (Z or ±hh:mm) — the backend field is a
// timezone-aware datetime.
const isoDateTime = z.string().datetime({ offset: true });

export const securityIncidentCreateSchema = z.object({
  title: z.string().trim().min(1, "Title is required"),
  severity: z.enum(SECURITY_INCIDENT_SEVERITIES),
  description: z.string().trim().min(1, "Description is required"),
  detected_at: isoDateTime,
});
export type SecurityIncidentCreate = z.infer<typeof securityIncidentCreateSchema>;

export const securityIncidentUpdateSchema = z
  .object({
    status: z.enum(SECURITY_INCIDENT_STATUSES).optional(),
    description: z.string().trim().min(1, "Description cannot be blank").optional(),
    resolved_at: isoDateTime.optional(),
  })
  .refine((v) => Object.values(v).some((x) => x !== undefined), {
    message: "Change at least one field",
  });
export type SecurityIncidentUpdate = z.infer<typeof securityIncidentUpdateSchema>;

/**
 * One pip-audit advisory, as flattened by the scan_dependencies beat.
 * `description` is free text from an external advisory database — render it
 * as plain text only (portal contract E: never dangerouslySetInnerHTML).
 * There is no severity: pip-audit does not report one.
 */
export interface DependencyFinding {
  package: string;
  installed_version: string;
  fix_versions: string[];
  advisory_id: string;
  description: string;
}

export interface DependencyScan {
  id: string;
  ecosystem: string;
  tool: string;
  vulnerability_count: number;
  findings: DependencyFinding[];
  scanned_at: string;
  created_at: string;
}

export interface SecurityIncident {
  id: string;
  title: string;
  severity: SecurityIncidentSeverity;
  status: SecurityIncidentStatus;
  description: string;
  detected_at: string;
  resolved_at: string | null;
  created_by_platform_user_id: string;
  created_at: string;
  updated_at: string;
}

// ---------------------------------------------------------------------------
// Form schemas (contract J). The form collects a date (DateInput, ISO
// YYYY-MM-DD) and a 24h time separately, both interpreted as UTC, and the
// helpers below turn them into the API bodies above.
// ---------------------------------------------------------------------------

const isoDate = z.string().regex(/^\d{4}-\d{2}-\d{2}$/, "Enter a date");
const time24 = z.string().regex(/^([01]\d|2[0-3]):[0-5]\d$/, "Enter a time (HH:MM, 24h)");

function utcIso(date: string, time: string): string {
  return `${date}T${time}:00Z`;
}

/** Split an ISO datetime into UTC date (YYYY-MM-DD) + time (HH:MM) parts. */
export function isoToUtcParts(iso: string | null): { date: string; time: string } {
  if (!iso) return { date: "", time: "" };
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return { date: "", time: "" };
  const s = d.toISOString(); // always UTC: YYYY-MM-DDTHH:MM:SS.sssZ
  return { date: s.slice(0, 10), time: s.slice(11, 16) };
}

export const securityIncidentCreateFormSchema = z.object({
  title: z.string().trim().min(1, "Title is required"),
  severity: z.enum(SECURITY_INCIDENT_SEVERITIES),
  description: z.string().trim().min(1, "Description is required"),
  detected_date: isoDate,
  detected_time: time24,
});
export type SecurityIncidentCreateForm = z.infer<typeof securityIncidentCreateFormSchema>;

export function incidentCreateFormToBody(v: SecurityIncidentCreateForm): SecurityIncidentCreate {
  return securityIncidentCreateSchema.parse({
    title: v.title,
    severity: v.severity,
    description: v.description,
    detected_at: utcIso(v.detected_date, v.detected_time),
  });
}

export const securityIncidentUpdateFormSchema = z
  .object({
    status: z.enum(SECURITY_INCIDENT_STATUSES),
    description: z.string().trim().min(1, "Description cannot be blank"),
    resolved_date: z.union([z.literal(""), isoDate]),
    resolved_time: z.union([z.literal(""), time24]),
  })
  .refine((v) => (v.resolved_date === "") === (v.resolved_time === ""), {
    message: "Enter both a resolved date and time, or neither",
    path: ["resolved_time"],
  });
export type SecurityIncidentUpdateForm = z.infer<typeof securityIncidentUpdateFormSchema>;

/** A PATCH body with only the changed fields present (never `undefined`). */
export interface SecurityIncidentPatch {
  status?: SecurityIncidentStatus;
  description?: string;
  resolved_at?: string;
}

/**
 * Diff the form against the stored incident: only changed fields are sent.
 * Returns null when nothing changed. Clearing resolved_at is not supported by
 * the API (null means "leave unchanged"), so an emptied resolved date is a
 * no-op rather than a clear.
 */
export function incidentUpdateFormToPatch(
  incident: SecurityIncident,
  v: SecurityIncidentUpdateForm,
): SecurityIncidentPatch | null {
  const patch: SecurityIncidentPatch = {};
  if (v.status !== incident.status) patch.status = v.status;
  const description = v.description.trim();
  if (description !== incident.description) patch.description = description;
  if (v.resolved_date !== "" && v.resolved_time !== "") {
    const next = utcIso(v.resolved_date, v.resolved_time);
    const prev = incident.resolved_at ? new Date(incident.resolved_at).getTime() : null;
    if (prev !== new Date(next).getTime()) patch.resolved_at = next;
  }
  return Object.keys(patch).length === 0 ? null : patch;
}
