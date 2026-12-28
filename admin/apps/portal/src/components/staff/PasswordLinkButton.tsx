"use client";

import { Button, toast } from "@sacco/ui";
import { useTypedMutation } from "@sacco/api-client";
import { apiErrorMessage } from "@/lib/api-error";
import { passwordEmailMessage, type PasswordEmail } from "./copy";

/** Emails someone a link to choose a new password. */
export function PasswordLinkButton({
  email,
  send,
}: {
  email: string;
  send: () => Promise<{ data?: PasswordEmail; error?: unknown }>;
}) {
  const mutation = useTypedMutation<PasswordEmail, void>(
    async () => {
      const res = await send();
      if (res.error) throw res.error;
      return res.data!;
    },
    {
      onSuccess: (data) => {
        const description = passwordEmailMessage(email, data);
        if (data.password_email_on) toast.success("Password link on its way", { description });
        else toast.warning("Password link not sent", { description });
      },
      onError: (error) => {
        toast.error("The password link was not sent", {
          description: apiErrorMessage(error, "Please try again."),
        });
      },
    },
  );

  return (
    <Button variant="secondary" disabled={mutation.isPending} onClick={() => mutation.mutate()}>
      Email a password link
    </Button>
  );
}
