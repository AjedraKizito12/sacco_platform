"use client";

import { useRouter } from "next/navigation";
import { useForm } from "react-hook-form";
import { zodResolver } from "@hookform/resolvers/zod";
import {
  Button,
  Card,
  DateInput,
  FormField,
  Input,
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
  Textarea,
  toast,
} from "@sacco/ui";
import { queryKeys, useTypedMutation } from "@sacco/api-client";
import {
  incidentUpdateFormToPatch,
  isoToUtcParts,
  SECURITY_INCIDENT_STATUSES,
  securityIncidentUpdateFormSchema,
  type SecurityIncident,
  type SecurityIncidentPatch,
  type SecurityIncidentUpdateForm,
} from "@sacco/schemas";
import { useAuth } from "@/auth/use-auth";
import { apiErrorMessage } from "@/lib/api-error";

const STATUS_LABEL: Record<SecurityIncident["status"], string> = {
  open: "Open",
  investigating: "Investigating",
  resolved: "Resolved",
  closed: "Closed",
};

/**
 * Inline status/description/resolved-at update. Sends a diff-based PATCH
 * (only changed fields). Rendered only for `platform.security.incidents.write`.
 */
export function UpdateIncidentForm({ incident }: { incident: SecurityIncident }) {
  const router = useRouter();
  const { resources } = useAuth();
  const resolved = isoToUtcParts(incident.resolved_at);
  const form = useForm<SecurityIncidentUpdateForm>({
    resolver: zodResolver(securityIncidentUpdateFormSchema),
    defaultValues: {
      status: incident.status,
      description: incident.description,
      resolved_date: resolved.date,
      resolved_time: resolved.time,
    },
  });

  const mutation = useTypedMutation<unknown, SecurityIncidentPatch>(
    async (patch) => {
      const res = await (resources.security.updateIncident(incident.id, patch) as Promise<{
        data?: SecurityIncident;
        error?: unknown;
      }>);
      if (res.error) throw res.error;
      return res.data;
    },
    {
      invalidates: [queryKeys.security.root()],
      onSuccess: () => {
        toast.success("Incident updated");
        router.refresh();
      },
      onError: (error) => {
        toast.error("The incident was not updated", {
          description: apiErrorMessage(error, "Please try again."),
        });
      },
    },
  );

  const onSubmit = form.handleSubmit((values) => {
    const patch = incidentUpdateFormToPatch(incident, values);
    if (patch === null) {
      toast.info("Nothing to update");
      return;
    }
    mutation.mutate(patch);
  });

  return (
    <Card className="flex flex-col gap-4 p-6">
      <h2 className="text-[var(--text-h5)] font-semibold">Update incident</h2>
      <form className="flex flex-col gap-4" onSubmit={onSubmit} noValidate>
        <FormField
          control={form.control}
          name="status"
          label="Status"
          required
          render={({ field, id, describedBy, invalid }) => (
            <Select value={field.value} onValueChange={field.onChange}>
              <SelectTrigger
                id={id}
                className="w-56"
                aria-describedby={describedBy}
                aria-invalid={invalid}
              >
                <SelectValue placeholder="Select a status" />
              </SelectTrigger>
              <SelectContent>
                {SECURITY_INCIDENT_STATUSES.map((s) => (
                  <SelectItem key={s} value={s}>
                    {STATUS_LABEL[s]}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          )}
        />
        <FormField
          control={form.control}
          name="description"
          label="Description"
          required
          render={({ field, id, describedBy, invalid }) => (
            <Textarea
              id={id}
              rows={5}
              aria-describedby={describedBy}
              aria-invalid={invalid}
              {...field}
            />
          )}
        />
        <div className="grid max-w-md grid-cols-2 gap-4">
          <FormField
            control={form.control}
            name="resolved_date"
            label="Resolved on (UTC)"
            helpText="Optional. Once set it can be changed but not cleared."
            render={({ field, id, describedBy, invalid }) => (
              <DateInput
                id={id}
                aria-describedby={describedBy}
                aria-invalid={invalid}
                value={field.value}
                onValueChange={field.onChange}
                onBlur={field.onBlur}
              />
            )}
          />
          <FormField
            control={form.control}
            name="resolved_time"
            label="Time (UTC, 24h)"
            render={({ field, id, describedBy, invalid }) => (
              <Input
                id={id}
                type="time"
                aria-describedby={describedBy}
                aria-invalid={invalid}
                {...field}
              />
            )}
          />
        </div>
        <div>
          <Button type="submit" disabled={mutation.isPending}>
            Save changes
          </Button>
        </div>
      </form>
    </Card>
  );
}
