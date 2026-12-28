// Mirrors app/platform_/impersonations/schemas.py (support access).

/** A platform user's own request, as they follow it. */
export interface SupportAccessRequestOut {
  id: string;
  tenant_id: string;
  reason: string;
  status: string; // pending | approved | rejected | cancelled | expired
  requested_at: string;
  expires_at: string;
  decided_at: string | null;
  impersonation_id: string | null;
}

export interface SaccoSupportRequestOut {
  id: string;
  requested_by_name: string;
  requested_by_email: string;
  reason: string;
  requested_at: string;
  expires_at: string;
}

export interface SaccoSupportSessionOut {
  id: string;
  visitor_name: string;
  visitor_email: string;
  reason: string;
  started_at: string;
  expires_at: string;
}

/** What the SACCO's admin sees: who is asking, and who is looking in now. */
export interface SaccoSupportAccessOut {
  access_minutes: number;
  requests: SaccoSupportRequestOut[];
  sessions: SaccoSupportSessionOut[];
}
