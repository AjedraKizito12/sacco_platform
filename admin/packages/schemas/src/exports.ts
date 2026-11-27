import { z } from "zod";

// Mirrors app/modules/exports: export types, formats, request validation, and
// the MemberExport read shape (MemberExportOut).

export const EXPORT_TYPES = [
  "savings_statement",
  "loan_statement",
  "share_statement",
  "full_record",
] as const;
export type ExportType = (typeof EXPORT_TYPES)[number];

export const EXPORT_FORMATS = ["pdf", "xlsx", "csv"] as const;
export type ExportFormat = (typeof EXPORT_FORMATS)[number];

export const EXPORT_STATUSES = [
  "queued",
  "processing",
  "ready",
  "failed",
  "expired",
  "cancelled",
] as const;
export type ExportStatus = (typeof EXPORT_STATUSES)[number];

export const exportRequestSchema = z
  .object({
    export_type: z.enum(EXPORT_TYPES),
    format: z.enum(EXPORT_FORMATS),
    from_date: z.string().date().optional(),
    to_date: z.string().date().optional(),
  })
  .refine((v) => !(v.from_date && v.to_date) || v.from_date <= v.to_date, {
    message: "from_date must be on or before to_date",
    path: ["to_date"],
  });

export type ExportRequest = z.infer<typeof exportRequestSchema>;

export interface MemberExport {
  id: string;
  member_id: string;
  export_type: string;
  format: string;
  status: ExportStatus;
  file_name: string | null;
  file_size_bytes: number | null;
  available_until: string | null;
  failure_reason: string | null;
  created_at: string;
  completed_at: string | null;
}

// The 202 body returned by the create endpoints.
export interface ExportAccepted {
  id: string;
  status: string;
  status_url: string;
}
