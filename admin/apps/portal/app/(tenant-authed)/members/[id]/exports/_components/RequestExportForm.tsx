"use client";

import { useRouter } from "next/navigation";
import { useForm } from "react-hook-form";
import { zodResolver } from "@hookform/resolvers/zod";
import {
  Button,
  Card,
  DateInput,
  FormField,
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
  toast,
} from "@sacco/ui";
import { useTypedMutation } from "@sacco/api-client";
import {
  EXPORT_FORMATS,
  EXPORT_TYPES,
  exportRequestSchema,
  type ExportRequest,
} from "@sacco/schemas";
import { useAuth } from "@/auth/use-auth";
import { apiErrorMessage } from "@/lib/api-error";

const TYPE_LABELS: Record<(typeof EXPORT_TYPES)[number], string> = {
  savings_statement: "Savings statement",
  loan_statement: "Loan statement",
  share_statement: "Share statement",
  full_record: "Full record",
};
const FORMAT_LABELS: Record<(typeof EXPORT_FORMATS)[number], string> = {
  pdf: "PDF",
  xlsx: "Excel (XLSX)",
  csv: "CSV",
};

export function RequestExportForm({ memberId }: { memberId: string }) {
  const router = useRouter();
  const { resources } = useAuth();

  const form = useForm<ExportRequest>({
    resolver: zodResolver(exportRequestSchema),
    defaultValues: { export_type: "full_record", format: "pdf" },
  });

  // Idempotency-Key is auto-injected by the api-client idempotency middleware
  // (contract L) — the form does not set it.
  const mutation = useTypedMutation<unknown, ExportRequest>(
    async (vars) => {
      const body: Record<string, unknown> = {
        export_type: vars.export_type,
        format: vars.format,
      };
      if (vars.from_date) body["from_date"] = vars.from_date;
      if (vars.to_date) body["to_date"] = vars.to_date;
      const res = (await resources.exports.request(memberId, body as never)) as {
        data?: unknown;
        error?: unknown;
      };
      if (res.error) throw res.error;
      return res.data;
    },
    {
      onSuccess: () => {
        toast.success("Export queued — it will be ready to download shortly.");
        form.reset({ export_type: "full_record", format: "pdf" });
        router.refresh();
      },
      onError: (err) =>
        toast.error("The export was not requested", {
          description: apiErrorMessage(err, "Please try again."),
        }),
    },
  );

  return (
    <Card className="p-6">
      <form
        className="grid grid-cols-1 gap-4 sm:grid-cols-2"
        onSubmit={form.handleSubmit((v) => mutation.mutate(v))}
      >
        <FormField
          control={form.control}
          name="export_type"
          label="Export type"
          required
          render={({ field, id, describedBy, invalid }) => (
            <Select value={field.value} onValueChange={field.onChange}>
              <SelectTrigger id={id} aria-describedby={describedBy} aria-invalid={invalid}>
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                {EXPORT_TYPES.map((t) => (
                  <SelectItem key={t} value={t}>
                    {TYPE_LABELS[t]}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          )}
        />
        <FormField
          control={form.control}
          name="format"
          label="Format"
          required
          render={({ field, id, describedBy, invalid }) => (
            <Select value={field.value} onValueChange={field.onChange}>
              <SelectTrigger id={id} aria-describedby={describedBy} aria-invalid={invalid}>
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                {EXPORT_FORMATS.map((f) => (
                  <SelectItem key={f} value={f}>
                    {FORMAT_LABELS[f]}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          )}
        />
        <FormField
          control={form.control}
          name="from_date"
          label="From date (optional)"
          render={({ field, id, describedBy, invalid }) => (
            <DateInput
              id={id}
              aria-describedby={describedBy}
              aria-invalid={invalid}
              value={field.value ?? ""}
              onValueChange={field.onChange}
              onBlur={field.onBlur}
              name={field.name}
              ref={field.ref}
            />
          )}
        />
        <FormField
          control={form.control}
          name="to_date"
          label="To date (optional)"
          render={({ field, id, describedBy, invalid }) => (
            <DateInput
              id={id}
              aria-describedby={describedBy}
              aria-invalid={invalid}
              value={field.value ?? ""}
              onValueChange={field.onChange}
              onBlur={field.onBlur}
              name={field.name}
              ref={field.ref}
            />
          )}
        />
        <div className="sm:col-span-2">
          <Button type="submit" disabled={mutation.isPending}>
            {mutation.isPending ? "Requesting…" : "Request export"}
          </Button>
        </div>
      </form>
    </Card>
  );
}
