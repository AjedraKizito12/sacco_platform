import Link from "next/link";
import { FormattedDate } from "@sacco/ui";
import { MEMBER_IDENTITY_FIELDS, type IdentityChange, type MemberDetailField } from "@sacco/schemas";

const FIELDS = new Map<string, MemberDetailField>(MEMBER_IDENTITY_FIELDS.map((f) => [f.key, f]));

function Value({ field, value }: { field: MemberDetailField | undefined; value: string | null }) {
  if (!value) return "—";
  if (field?.kind === "date") return <FormattedDate value={value} />;
  return field?.options?.find((o) => o.value === value)?.label ?? value;
}

/** What an approver compares: the old and new value of every field, side by side. */
export function IdentityChangeView({
  payload,
  changes,
}: {
  payload: Record<string, unknown>;
  changes: IdentityChange[];
}) {
  return (
    <div className="flex flex-col gap-4">
      <p>
        <Link href={`/members/${String(payload["member_id"])}`} className="text-[var(--text-link)]">
          {String(payload["member"])} ({String(payload["member_number"])})
        </Link>
      </p>
      <div className="overflow-x-auto">
        <table className="w-full text-left">
          <thead>
            <tr className="border-b border-[var(--border-default)]">
              <th className="py-2 pr-4 font-medium">Field</th>
              <th className="py-2 pr-4 font-medium">Old</th>
              <th className="py-2 font-medium">New</th>
            </tr>
          </thead>
          <tbody>
            {changes.map(({ field, before, after }) => (
              <tr key={field} className="border-b border-[var(--border-default)] last:border-0">
                <td className="py-2 pr-4 text-[var(--text-secondary)]">
                  {FIELDS.get(field)?.label ?? field}
                </td>
                <td className="break-words py-2 pr-4">
                  <Value field={FIELDS.get(field)} value={before} />
                </td>
                <td className="break-words py-2 font-medium">
                  <Value field={FIELDS.get(field)} value={after} />
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {changes.some((c) => c.field === "email") ? (
        <p className="text-[var(--text-secondary)]">
          Members sign in with their email. Approving signs this member out everywhere, ends unused
          password links and sends a notice to the old address.
        </p>
      ) : null}
      <p>
        <span className="text-[var(--text-secondary)]">Reason: </span>
        {String(payload["reason"] ?? "—")}
      </p>
    </div>
  );
}
