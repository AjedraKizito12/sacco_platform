import type { SecurityIncidentSeverity } from "@sacco/schemas";

// Severity is a classification, not a lifecycle status, so it renders as text
// rather than through StatusBadge (contract S covers statuses only).
export const SEVERITY_LABEL: Record<SecurityIncidentSeverity, string> = {
  low: "Low",
  medium: "Medium",
  high: "High",
  critical: "Critical",
};
