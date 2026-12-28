"use client";

import { useState } from "react";
import { useRouter } from "next/navigation";
import { useForm } from "react-hook-form";
import { zodResolver } from "@hookform/resolvers/zod";
import {
  Button,
  Card,
  FormattedDateTime,
  FormField,
  StatusBadge,
  Textarea,
  toast,
} from "@sacco/ui";
import { useTypedMutation } from "@sacco/api-client";
import {
  impersonationRequestSchema,
  type ImpersonationRequestInput,
  type SupportAccessRequestOut,
  type TenantOut,
} from "@sacco/schemas";
import { useAuth } from "@/auth/use-auth";
import { apiErrorMessage } from "@/lib/api-error";

export interface ActiveImpersonation {
  id: string;
  expires_at: string;
}

export function ImpersonateTenantPanel({
  tenant,
  activeForTenant,
  latestRequest,
}: {
  tenant: TenantOut;
  activeForTenant: ActiveImpersonation[];
  latestRequest: SupportAccessRequestOut | null;
}) {
  const router = useRouter();
  const { resources } = useAuth();
  const [entering, setEntering] = useState<string | null>(null);

  const form = useForm<ImpersonationRequestInput>({
    resolver: zodResolver(impersonationRequestSchema),
    defaultValues: { reason: "" },
  });

  const requestMutation = useTypedMutation<unknown, ImpersonationRequestInput>(
    async (vars) => {
      // resources.impersonations.request is typed Promise<never>; cast to { data, error }.
      const res = await (
        resources.impersonations.request({ tenant_id: tenant.id, reason: vars.reason }) as Promise<{
          data?: unknown;
          error?: unknown;
        }>
      );
      if (res.error) throw res.error;
      return res.data;
    },
    {
      onSuccess: () => {
        toast.success("Request sent", {
          description: `${tenant.name}'s admin decides. Come back here once they have answered.`,
        });
        form.reset();
        router.refresh();
      },
      onError: (error) => {
        toast.error("The request was not sent", {
          description: apiErrorMessage(error, "Please try again."),
        });
      },
    },
  );

  const withdrawal = useTypedMutation<unknown, string>(
    async (requestId) => {
      const res = await (
        resources.impersonations.cancelRequest(requestId) as Promise<{
          data?: unknown;
          error?: unknown;
        }>
      );
      if (res.error) throw res.error;
      return res.data;
    },
    {
      onSuccess: () => {
        toast.success("Request withdrawn");
        router.refresh();
      },
      onError: (error) => {
        toast.error("The request was not withdrawn", {
          description: apiErrorMessage(error, "Please try again."),
        });
        router.refresh();
      },
    },
  );

  async function enterSession(impersonationId: string) {
    setEntering(impersonationId);
    try {
      const res = await fetch("/api/impersonation/activate", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          impersonation_id: impersonationId,
          tenant_id: tenant.id,
          tenant_name: tenant.name,
        }),
      });
      if (!res.ok) {
        const body = (await res.json().catch(() => null)) as { detail?: string } | null;
        toast.error("Couldn’t open the SACCO", {
          description: apiErrorMessage(body, "Access may have ended. Ask again."),
        });
        return;
      }
      // Full-page navigation so middleware re-resolves into the tenant context
      // (the tenant slug cookie is now set).
      window.location.assign("/");
    } finally {
      setEntering(null);
    }
  }

  const waiting = latestRequest?.status === "pending" ? latestRequest : null;

  return (
    <div className="flex max-w-xl flex-col gap-6">
      {activeForTenant.length > 0 ? (
        <Card className="flex flex-col gap-3 p-6">
          <h2 className="text-[var(--text-h5)] font-semibold">Access allowed</h2>
          {activeForTenant.map((imp) => (
            <div key={imp.id} className="flex items-center justify-between gap-4">
              <span className="text-[var(--text-secondary)]">
                View only, until <FormattedDateTime value={imp.expires_at} />
              </span>
              <Button
                variant="primary"
                disabled={entering !== null}
                onClick={() => void enterSession(imp.id)}
              >
                Open SACCO
              </Button>
            </div>
          ))}
        </Card>
      ) : null}

      {latestRequest ? (
        <Card className="flex flex-col gap-3 p-6">
          <div className="flex items-center justify-between gap-4">
            <h2 className="text-[var(--text-h5)] font-semibold">Your latest request</h2>
            <StatusBadge entity="support_access_request" status={latestRequest.status} />
          </div>
          <p className="text-[var(--text-secondary)]">{latestRequest.reason}</p>
          {waiting ? (
            <>
              <p className="text-[var(--text-secondary)]">
                Waiting for {tenant.name}&apos;s admin. The request lapses{" "}
                <FormattedDateTime value={waiting.expires_at} />.
              </p>
              <div>
                <Button
                  variant="secondary"
                  disabled={withdrawal.isPending}
                  onClick={() => withdrawal.mutate(waiting.id)}
                >
                  Withdraw request
                </Button>
              </div>
            </>
          ) : null}
        </Card>
      ) : null}

      {waiting ? null : (
        <Card className="flex flex-col gap-4 p-6">
          <h2 className="text-[var(--text-h5)] font-semibold">Ask the SACCO for access</h2>
          <p className="text-[var(--text-secondary)]">
            Only this SACCO&apos;s admin can allow it. Access is view only and time-limited, and
            the SACCO can end it at any time.
          </p>
          <form
            noValidate
            className="flex flex-col gap-5"
            onSubmit={form.handleSubmit((values) => requestMutation.mutate(values))}
          >
            <FormField
              control={form.control}
              name="reason"
              label="Reason"
              required
              helpText="The SACCO's admin reads this. Minimum 10 characters."
              render={({ field, id, describedBy, invalid }) => (
                <Textarea
                  id={id}
                  rows={3}
                  aria-describedby={describedBy}
                  aria-invalid={invalid}
                  {...field}
                />
              )}
            />
            <div>
              <Button type="submit" disabled={requestMutation.isPending}>
                Ask for access
              </Button>
            </div>
          </form>
        </Card>
      )}
    </div>
  );
}
