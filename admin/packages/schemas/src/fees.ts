// admin/packages/schemas/src/fees.ts
import { z } from "zod";
import { currencyCode, idempotencyKey, isoDate, moneyString, uuid } from "./common";
import { reversalSchema, type ReversalFields, type ReversalInput } from "./reversals";

export const feeApplicableToSchema = z.enum([
  "member",
  "loan",
  "savings_account",
  "share_account",
]);

export const feeAmountKindSchema = z.enum([
  "fixed",
  "percentage",
  "tiered",
]);

export const feeTriggerKindSchema = z.enum([
  "event",
  "schedule",
  "manual",
]);

export const feeTypeSchema = z.object({
  // No code: the API makes one from the name.
  name: z.string().trim().min(1).max(200),
  description: z.string().trim().max(1000).optional().or(z.literal("")),
  applicable_to: feeApplicableToSchema,
  amount_kind: feeAmountKindSchema,
  amount: moneyString({ min: "0" }),
  currency: currencyCode.default("UGX"),
  trigger_kind: feeTriggerKindSchema,
  event_name: z.string().trim().max(100).optional().or(z.literal("")),
  schedule_config: z.record(z.string(), z.unknown()).optional(),
  gl_income_account_code: z.string().trim().min(1).max(20),
  gl_receivable_account_code: z.string().trim().min(1).max(20),
  requires_collection: z.boolean().default(true),
});

export const feeTypePatchSchema = z
  .object({
    name: z.string().trim().min(1).max(200).optional(),
    description: z.string().trim().max(1000).optional().or(z.literal("")),
    amount: moneyString({ min: "0" }).optional(),
    is_active: z.boolean().optional(),
    requires_collection: z.boolean().optional(),
  })
  .strict();

export const feeAssessmentSchema = z.object({
  fee_type_id: uuid,
  target_type: z.enum(["member", "loan", "savings_account", "share_account"]),
  target_id: uuid,
  period_start: isoDate,
  period_end: isoDate.optional().or(z.literal("")),
});

export const feeCollectionSchema = z.object({
  fee_assessment_id: uuid,
  amount: moneyString({ min: "0.01" }),
  method: z.enum(["cash", "journal_voucher"]),
  contra_account_id: uuid,
  idempotency_key: idempotencyKey,
});

export const feeWaiverSchema = reversalSchema;
export type FeeWaiverInput = ReversalInput;

/** The day a SACCO admin confirms scheduled charging from. */
export const feeChargingConfirmSchema = z.object({ starts_on: isoDate });

export type FeeChargingConfirmInput = z.infer<typeof feeChargingConfirmSchema>;
export type FeeTypeInput = z.infer<typeof feeTypeSchema>;
export type FeeTypePatchInput = z.infer<typeof feeTypePatchSchema>;
export type FeeAssessmentInput = z.infer<typeof feeAssessmentSchema>;
export type FeeCollectionInput = z.infer<typeof feeCollectionSchema>;

// Mirror app/modules/fees/schemas.py. Decimals are JSON strings.
export interface FeeTypeOut {
  id: string;
  code: string;
  name: string;
  description: string | null;
  applicable_to: string;
  amount_kind: string;
  amount: string;
  percentage_basis: string | null;
  percentage_rate: string | null;
  currency: string;
  trigger_kind: string;
  event_name: string | null;
  schedule_config: Record<string, unknown> | null;
  charging_starts_on: string | null;
  /** What the daily job does with this fee; null when it has no schedule. */
  charging_status: "not_confirmed" | "starts_later" | "charging" | "off" | null;
  gl_income_account_code: string;
  gl_receivable_account_code: string;
  is_active: boolean;
  requires_collection: boolean;
}

/** What the first scheduled run would charge if it started on this date. */
export interface FeeChargingPreviewOut {
  first_charge_on: string;
  period_start: string;
  period_end: string;
  next_charge_on: string;
  /** Members are charged on the first date and again within 60 days. */
  next_charge_soon: boolean;
  active_members: number;
  members_to_charge: number;
  amount_each: string;
  total: string;
  currency: string;
}

export interface FeeCollectionOut extends ReversalFields {
  id: string;
  fee_assessment_id: string;
  amount: string;
  collected_at: string;
  method: string;
  collected_by: string;
  journal_entry_id: string;
  idempotency_key: string;
}

export interface FeeAssessmentOut {
  id: string;
  fee_type_id: string;
  target_type: string;
  target_id: string;
  period_start: string;
  period_end: string | null;
  amount: string;
  currency: string;
  status: string;
  assessed_at: string;
  due_at: string | null;
  paid_at: string | null;
  waived_by: string | null;
  waiver_reason: string | null;
  /** What was forgiven; less than `amount` when part had been paid. */
  waived_amount: string | null;
  waived_at: string | null;
  waiver_journal_entry_id: string | null;
  journal_entry_id: string;
}

export interface FeeAssessmentDetailOut extends FeeAssessmentOut {
  collections: FeeCollectionOut[];
  owed: string;
  /** A waiver waiting for approval. */
  waiver_request_id: string | null;
  can_waive: boolean;
}
