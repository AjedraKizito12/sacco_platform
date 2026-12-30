"use client";

import { useState } from "react";
import { useRouter } from "next/navigation";
import { Button, Card, toast } from "@sacco/ui";
import { queryKeys, useTypedMutation } from "@sacco/api-client";
import type { EnablePortalAccessOut, MemberOut } from "@sacco/schemas";
import { useAuth } from "@/auth/use-auth";
import { apiErrorMessage } from "@/lib/api-error";
import { OneTimeModal } from "@/components/OneTimeModal";

/** Why a member can't be given portal access yet, or null when they can. */
function blockedReason(member: MemberOut): string | null {
  if (!member.email) return "Members sign in with their email, and this member has none on record.";
  if (member.status !== "active") return "Only active members can sign in to the member portal.";
  return null;
}

/** Lets staff give a member their portal password code; the member is emailed too. */
export function PortalAccessCard({ member, slug }: { member: MemberOut; slug: string }) {
  const router = useRouter();
  const { resources } = useAuth();
  const [issued, setIssued] = useState<EnablePortalAccessOut | null>(null);
  const [turnedOn, setTurnedOn] = useState(false);
  const on = member.portal_enabled || turnedOn;
  const blocked = blockedReason(member);

  const mutation = useTypedMutation<EnablePortalAccessOut, void>(
    async () => {
      const res = (await resources.members.enablePortalAccess(member.id)) as {
        data?: EnablePortalAccessOut;
        error?: unknown;
      };
      if (res.error) throw res.error;
      return res.data!;
    },
    {
      invalidates: [queryKeys.members.root()],
      onSuccess: (data) => {
        setIssued(data);
        setTurnedOn(true);
        router.refresh();
      },
      onError: (error) => {
        toast.error("Portal access was not set up", {
          description: apiErrorMessage(error, "Please try again."),
        });
      },
    },
  );

  const page = `${typeof window === "undefined" ? "" : window.location.origin}/member/set-password?tenant=${encodeURIComponent(slug)}`;

  return (
    <Card className="flex flex-col gap-3 p-6">
      <h2 className="text-[var(--text-h5)] font-semibold">Member portal</h2>
      <p className="text-[var(--text-secondary)]">
        {blocked ??
          (on
            ? "Portal access is on. If the member can't sign in, give them a new password code."
            : "Portal access is off. Setting it up gives you a password code to hand over, and emails the member their own link.")}
      </p>
      <div>
        <Button
          variant="secondary"
          disabled={blocked !== null || mutation.isPending}
          onClick={() => mutation.mutate()}
        >
          {on ? "New password code" : "Set up portal access"}
        </Button>
      </div>
      <OneTimeModal
        open={issued !== null}
        onAcknowledge={() => setIssued(null)}
        title="Member's password code"
        description={`Give this code to ${member.full_name} privately. They open ${page}, paste it into "Reset token" and choose a password.`}
        payload={issued?.set_password_token ?? ""}
        payloadLabel="Password code"
        warningCopy={
          issued?.password_email_on
            ? `${member.email} will also get an email with their own link. The code and the link work for 24 hours, and using one ends the other.`
            : "Email is switched off on this system, so the member gets no email. The code works for 24 hours."
        }
      />
    </Card>
  );
}
