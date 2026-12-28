"use client";

import { useState } from "react";
import { Button, toast } from "@sacco/ui";
import { useTypedMutation } from "@sacco/api-client";
import { apiErrorMessage } from "@/lib/api-error";
import { OneTimeModal } from "@/components/OneTimeModal";
import type { PasswordCode } from "./CreateStaffDialog";

interface ResetToken {
  token: string;
  ttlSeconds: number;
}

export function PasswordCodeButton({
  issue,
  instructions,
}: {
  issue: () => Promise<{ data?: PasswordCode; error?: unknown }>;
  instructions: string;
}) {
  const [reset, setReset] = useState<ResetToken | null>(null);

  const mutation = useTypedMutation<PasswordCode, void>(
    async () => {
      const res = await issue();
      if (res.error) throw res.error;
      return res.data!;
    },
    {
      onSuccess: (data) => {
        setReset({
          token: data.password_reset_token,
          ttlSeconds: data.password_reset_expires_in,
        });
      },
      onError: (error) => {
        toast.error("The password code was not created", {
          description: apiErrorMessage(error, "Please try again."),
        });
      },
    },
  );

  return (
    <>
      <Button variant="secondary" disabled={mutation.isPending} onClick={() => mutation.mutate()}>
        Reset password
      </Button>
      <OneTimeModal
        open={reset !== null}
        onAcknowledge={() => setReset(null)}
        title="Password code"
        description={instructions}
        payload={reset?.token ?? ""}
        payloadLabel="Password code"
        warningCopy={`Valid for ${Math.round((reset?.ttlSeconds ?? 0) / 3600)} hours.`}
      />
    </>
  );
}
