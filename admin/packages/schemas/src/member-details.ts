// Correcting a member's details. Mirrors ContactValues / IdentityValues in
// app/modules/members/schemas.py.
import { z } from "zod";
import { isoDate } from "./common";
import { ID_DOCUMENT_TYPES } from "./kyc";
import type { MemberOut } from "./member";

export interface MemberDetailField<K extends string = string> {
  key: K;
  label: string;
  kind: "text" | "multiline" | "tel" | "email" | "date" | "select";
  options?: readonly { value: string; label: string }[];
}

const GENDERS = [
  { value: "male", label: "Male" },
  { value: "female", label: "Female" },
  { value: "other", label: "Other" },
] as const;

const ID_DOCUMENTS = [
  { value: "national_id", label: "National ID" },
  { value: "passport", label: "Passport" },
  { value: "driving_license", label: "Driving license" },
] as const satisfies readonly { value: (typeof ID_DOCUMENT_TYPES)[number]; label: string }[];

/** Saved at once by staff with members.edit. */
export const MEMBER_CONTACT_FIELDS = [
  { key: "phone", label: "Phone", kind: "tel" },
  { key: "gender", label: "Gender", kind: "select", options: GENDERS },
  { key: "physical_address", label: "Physical address", kind: "multiline" },
  { key: "next_of_kin_name", label: "Next of kin name", kind: "text" },
  { key: "next_of_kin_phone", label: "Next of kin phone", kind: "tel" },
  { key: "occupation", label: "Occupation", kind: "text" },
] as const satisfies readonly MemberDetailField[];

/** Changed only once a second person approves. */
export const MEMBER_IDENTITY_FIELDS = [
  { key: "full_name", label: "Full name", kind: "text" },
  { key: "date_of_birth", label: "Date of birth", kind: "date" },
  { key: "email", label: "Email", kind: "email" },
  { key: "national_id_number", label: "National ID number", kind: "text" },
  { key: "id_document_type", label: "ID document type", kind: "select", options: ID_DOCUMENTS },
  { key: "id_document_number", label: "ID document number", kind: "text" },
  { key: "id_issued_date", label: "ID issued date", kind: "date" },
  { key: "id_expiry_date", label: "ID expiry date", kind: "date" },
] as const satisfies readonly MemberDetailField[];

export type MemberDetails = Record<string, string>;

/** What the form starts with. An empty box means "not on record". */
export function memberDetails(
  member: MemberOut,
  fields: readonly MemberDetailField[],
): MemberDetails {
  return Object.fromEntries(
    fields.map(({ key }) => [key, (member[key as keyof MemberOut] as string | null) ?? ""]),
  );
}

const blank = z.literal("");
const phone = z
  .string()
  .trim()
  .regex(/^\+?[0-9\s-]{7,20}$/, "Must be a valid phone number")
  .or(blank);
const text = (max: number) => z.string().trim().max(max);

const RULES: Record<string, z.ZodType<string, z.ZodTypeDef, string>> = {
  phone,
  next_of_kin_phone: phone,
  gender: z.enum(["male", "female", "other"]),
  physical_address: text(500),
  next_of_kin_name: text(200),
  occupation: text(200),
  full_name: text(200).min(1, "Full name is required"),
  date_of_birth: isoDate,
  email: z.string().trim().toLowerCase().email("Must be a valid email").or(blank),
  national_id_number: text(50),
  id_document_type: z.enum(ID_DOCUMENT_TYPES).or(blank),
  id_document_number: text(50),
  id_issued_date: isoDate.or(blank),
  id_expiry_date: isoDate.or(blank),
};

/**
 * Rules for a correction form. A value left as it was always passes: an old record
 * that breaks today's rules must not stop someone correcting another field.
 */
export function memberDetailsSchema(
  fields: readonly MemberDetailField[],
  original: MemberDetails,
  { withReason }: { withReason: boolean },
): z.ZodType<MemberDetails, z.ZodTypeDef, MemberDetails> {
  const shape: Record<string, z.ZodType<string, z.ZodTypeDef, string>> = {};
  for (const { key } of fields) {
    shape[key] = z.string().transform((value, ctx) => {
      if (value === original[key]) return value;
      const result = RULES[key]!.safeParse(value);
      if (result.success) return result.data;
      for (const issue of result.error.issues) ctx.addIssue(issue);
      return z.NEVER;
    });
  }
  if (withReason) {
    shape["reason"] = z.string().trim().min(10, "Reason must be at least 10 characters").max(500);
  }
  return z.object(shape) as unknown as z.ZodType<MemberDetails, z.ZodTypeDef, MemberDetails>;
}

export interface MemberCorrection {
  values: Record<string, string | null>;
  /** What was on the person's screen, so they never overwrite a newer value. */
  seen: Record<string, string | null>;
}

/** Only what was really changed, or null when nothing was. */
export function memberCorrection(
  fields: readonly MemberDetailField[],
  original: MemberDetails,
  values: MemberDetails,
): MemberCorrection | null {
  const changed = fields.filter(({ key }) => values[key] !== original[key]);
  if (changed.length === 0) return null;
  return {
    values: Object.fromEntries(changed.map(({ key }) => [key, values[key] || null])),
    seen: Object.fromEntries(changed.map(({ key }) => [key, original[key] || null])),
  };
}

export interface MemberEditOut {
  member: MemberOut;
  /** Member numbers of others with the same phone. */
  same_phone: string[];
}

/** One line of a members.change_identity request. */
export interface IdentityChange {
  field: string;
  before: string | null;
  after: string | null;
}

/** The changes on an identity request, or null when the payload isn't one. */
export function identityChanges(payload: Record<string, unknown>): IdentityChange[] | null {
  const parsed = z
    .array(
      z.object({
        field: z.string(),
        before: z.string().nullable(),
        after: z.string().nullable(),
      }),
    )
    .safeParse(payload["changes"]);
  return parsed.success ? parsed.data : null;
}
