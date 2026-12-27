"use client";

import { useState } from "react";
import { useRouter } from "next/navigation";
import { useForm } from "react-hook-form";
import { zodResolver } from "@hookform/resolvers/zod";
import {
  Button,
  DateInput,
  FormDialog,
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
  incidentCreateFormToBody,
  SECURITY_INCIDENT_SEVERITIES,
  securityIncidentCreateFormSchema,
  type SecurityIncident,
  type SecurityIncidentCreateForm,
} from "@sacco/schemas";
import { useAuth } from "@/auth/use-auth";
import { apiErrorMessage } from "@/lib/api-error";
import { SEVERITY_LABEL } from "./severity";

const EMPTY: SecurityIncidentCreateForm = {
  title: "",
  severity: "medium",
  description: "",
  detected_date: "",
  detected_time: "",
};

/**
 * "Log incident" button + dialog. Rendered only for callers holding
 * `platform.security.incidents.write` (admin+); the API enforces the same gate.
 */
export function CreateIncidentForm() {
  const router = useRouter();
  const { resources } = useAuth();
  const [open, setOpen] = useState(false);
  const form = useForm<SecurityIncidentCreateForm>({
    resolver: zodResolver(securityIncidentCreateFormSchema),
    defaultValues: EMPTY,
  });

  const close = () => {
    setOpen(false);
    form.reset(EMPTY);
  };

  const mutation = useTypedMutation<SecurityIncident | undefined, SecurityIncidentCreateForm>(
    async (values) => {
      const res = await (resources.security.createIncident(
        incidentCreateFormToBody(values),
      ) as Promise<{ data?: SecurityIncident; error?: unknown }>);
      if (res.error) throw res.error;
      return res.data;
    },
    {
      invalidates: [queryKeys.security.root()],
      onSuccess: (created) => {
        toast.success("Security incident logged");
        close();
        if (created) router.push(`/platform/security/incidents/${created.id}`);
        else router.refresh();
      },
      onError: (error) => {
        toast.error("The incident was not logged", {
          description: apiErrorMessage(error, "Please try again."),
        });
      },
    },
  );

  return (
    <>
      <Button onClick={() => setOpen(true)}>Log incident</Button>
      <FormDialog
        open={open}
        title="Log security incident"
        description="Record a security incident for the platform's incident log."
        className="max-w-lg"
        onDismiss={close}
        onSubmit={form.handleSubmit((values) => mutation.mutate(values))}
        footer={
          <>
            <Button type="button" variant="ghost" onClick={close}>
              Cancel
            </Button>
            <Button type="submit" disabled={mutation.isPending}>
              Log incident
            </Button>
          </>
        }
      >
        <FormField
          control={form.control}
          name="title"
          label="Title"
          required
          render={({ field, id, describedBy, invalid }) => (
            <Input id={id} aria-describedby={describedBy} aria-invalid={invalid} {...field} />
          )}
        />
        <FormField
          control={form.control}
          name="severity"
          label="Severity"
          required
          render={({ field, id, describedBy, invalid }) => (
            <Select value={field.value} onValueChange={field.onChange}>
              <SelectTrigger id={id} aria-describedby={describedBy} aria-invalid={invalid}>
                <SelectValue placeholder="Select a severity" />
              </SelectTrigger>
              <SelectContent>
                {SECURITY_INCIDENT_SEVERITIES.map((s) => (
                  <SelectItem key={s} value={s}>
                    {SEVERITY_LABEL[s]}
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
              rows={4}
              aria-describedby={describedBy}
              aria-invalid={invalid}
              {...field}
            />
          )}
        />
        <div className="grid grid-cols-2 gap-4">
          <FormField
            control={form.control}
            name="detected_date"
            label="Detected on (UTC)"
            required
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
            name="detected_time"
            label="Time (UTC, 24h)"
            required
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
      </FormDialog>
    </>
  );
}
