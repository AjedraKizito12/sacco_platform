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
