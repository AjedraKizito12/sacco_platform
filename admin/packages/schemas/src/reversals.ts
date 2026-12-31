import { z } from "zod";

// Mirror app/modules/reversals/schemas.py.
export type ReversalKind =
  | "savings_transaction"
  | "share_transaction"
  | "fee_collection"
  | "loan_repayment";

/** What a payment in a list says about reversing it. */
export interface ReversalNote {
  /** pending: asked for. reversed: taken back by `other_id`. reversal: takes back `other_id`. */
  status: "pending" | "reversed" | "reversal";
  other_id: string | null;
  at: string | null;
  /** For staff only. */
  reason: string | null;
  approval_request_id: string | null;
}

export interface ReversalFields {
  reversal?: ReversalNote | null;
  can_reverse?: boolean;
}

export const reversalSchema = z.object({
  reason: z
    .string()
    .trim()
    .min(5, "Say why, in at least 5 characters")
    .max(500, "Keep it under 500 characters"),
});
export type ReversalInput = z.infer<typeof reversalSchema>;
