"use client";

import { useState } from "react";
import { useRouter } from "next/navigation";
import { useForm } from "react-hook-form";
import { zodResolver } from "@hookform/resolvers/zod";
import {
  Button,
  ConfirmDialog,
  FormDialog,
  FormField,
  Textarea,
  toast,
} from "@sacco/ui";
import { queryKeys, useTypedMutation } from "@sacco/api-client";
import {
  approveActionSchema,
  rejectActionSchema,
  type ApproveActionInput,
  type RejectActionInput,
  type ApprovalRequestOut,
} from "@sacco/schemas";
import { useAuth } from "@/auth/use-auth";
import { apiErrorMessage } from "@/lib/api-error";
import { BlockedReason } from "@/components/BlockedReason";
import { toastApprovalOutcome } from "@/lib/approval-outcome";

export interface ApprovalActionsProps {
  requestId: string;
  status: string;
  requestedBy: string;
  currentUserId: string;
  subjectLabel: string;
  /** Says the API: not their own request, and their roles allow it. */
  canDecide: boolean;
  /** They gave one of the approvals and it waits for another. */
  hasApproved: boolean;
  /**
   * Set when the request approves a loan application. Rejecting or cancelling
   * then goes through the application, which closes both; the generic endpoints
   * would leave the application waiting for ever.
   */
  loanApplicationId?: string;
  /** Why the API would refuse an approval now. */
  blockedReason?: string;
}

export function ApprovalActions({
  requestId,
  status,
  requestedBy,
  currentUserId,
  subjectLabel,
  canDecide,
  hasApproved,
  loanApplicationId,
  blockedReason,
}: ApprovalActionsProps) {
  const router = useRouter();
  const { resources } = useAuth();

  const [approveOpen, setApproveOpen] = useState(false);
  const [rejectOpen, setRejectOpen] = useState(false);
  const [cancelOpen, setCancelOpen] = useState(false);

  const invalidates = [queryKeys.approvals.tenant(), queryKeys.approvals.detail(requestId)];

  const approveForm = useForm<ApproveActionInput>({
    resolver: zodResolver(approveActionSchema),
    defaultValues: { comment: "" },
  });
  const rejectForm = useForm<RejectActionInput>({
    resolver: zodResolver(rejectActionSchema),
    defaultValues: { reason: "" },
  });

  const approveMutation = useTypedMutation<ApprovalRequestOut | undefined, ApproveActionInput>(
    async (vars) => {
      const res = await (resources.makerChecker.approveTenant(
        requestId,
        vars as Record<string, unknown>,
      ) as Promise<{ data?: ApprovalRequestOut; error?: unknown }>);
      if (res.error) throw res.error;
      return res.data;
    },
    {
      invalidates,
      onSuccess: (data) => {
        toastApprovalOutcome(data);
        setApproveOpen(false);
        approveForm.reset();
        router.refresh();
      },
      onError: (error) =>
        toast.error("The request was not approved", {
          description: apiErrorMessage(error, "Please try again."),
        }),
    },
  );

  const rejectMutation = useTypedMutation<unknown, RejectActionInput>(
    async (vars) => {
      const body = vars as Record<string, unknown>;
      const res = await ((loanApplicationId
        ? resources.credit.rejectApplication(loanApplicationId, body)
        : resources.makerChecker.rejectTenant(requestId, body)) as Promise<{ data?: unknown; error?: unknown }>);
      if (res.error) throw res.error;
      return res.data;
    },
    {
      invalidates,
      onSuccess: () => {
        toast.success("Request rejected");
        setRejectOpen(false);
        rejectForm.reset();
        router.refresh();
      },
      onError: (error) =>
        toast.error("The request was not rejected", {
          description: apiErrorMessage(error, "Please try again."),
        }),
    },
  );

  const cancelMutation = useTypedMutation<unknown, void>(
    async () => {
      const res = await ((loanApplicationId
        ? resources.credit.withdrawApplication(loanApplicationId, {})
        : resources.makerChecker.cancelTenant(requestId, {})) as Promise<{
        data?: unknown;
        error?: unknown;
      }>);
      if (res.error) throw res.error;
      return res.data;
    },
    {
      invalidates,
      onSuccess: () => {
        toast.success("Request cancelled");
        setCancelOpen(false);
        router.refresh();
      },
      onError: (error) =>
        toast.error("The request was not cancelled", {
          description: apiErrorMessage(error, "Please try again."),
        }),
    },
  );

  if (status !== "pending") return null;

  const isOwnRequest = currentUserId === requestedBy;

  return (
    <div className="flex flex-col items-end gap-2">
      <div className="flex items-center gap-2">
      {isOwnRequest ? (
        <>
          <span className="text-[13px] text-[var(--text-tertiary)]">
            You submitted this request and cannot approve your own request.
          </span>
          <Button variant="destructive" onClick={() => setCancelOpen(true)}>
            Cancel request
          </Button>
        </>
      ) : !canDecide ? (
        <span className="text-[13px] text-[var(--text-tertiary)]">
          {hasApproved
            ? "You approved this request. Someone else must approve it too."
            : "Your roles don't let you decide this request."}
        </span>
      ) : (
        <>
          <Button
            variant="primary"
            disabled={!!blockedReason}
            aria-describedby={blockedReason ? "approve-blocked" : undefined}
            onClick={() => {
              approveForm.reset();
              setApproveOpen(true);
            }}
          >
            Approve
          </Button>
          <Button
            variant="destructive"
            onClick={() => {
              rejectForm.reset();
              setRejectOpen(true);
            }}
          >
            Reject
          </Button>
        </>
      )}
      </div>
      {blockedReason && canDecide ? (
        <BlockedReason id="approve-blocked">{blockedReason}</BlockedReason>
      ) : null}

      {/* Approve — checker side: approving EXECUTES the operation once quorum is met. */}
      {approveOpen ? (
        <FormDialog
          title={`Approve ${subjectLabel}`}
          description="Approving runs this operation now. When the quorum is met this executes immediately and cannot be undone here."
          onDismiss={() => setApproveOpen(false)}
          onSubmit={approveForm.handleSubmit((values) => approveMutation.mutate(values))}
          footer={
            <>
              <Button type="button" variant="ghost" onClick={() => setApproveOpen(false)}>
                Cancel
              </Button>
              <Button type="submit" disabled={approveMutation.isPending}>
                Approve and execute
              </Button>
            </>
          }
        >
          <FormField
            control={approveForm.control}
            name="comment"
            label="Comment (optional)"
            render={({ field, id, describedBy, invalid }) => (
              <Textarea
                id={id}
                rows={2}
                aria-describedby={describedBy}
                aria-invalid={invalid}
                {...field}
              />
            )}
          />
        </FormDialog>
      ) : null}

      {/* Reject — required reason. */}
      {rejectOpen ? (
        <FormDialog
          title={`Reject ${subjectLabel}`}
          description="Rejecting closes this request without running the operation."
          onDismiss={() => setRejectOpen(false)}
          onSubmit={rejectForm.handleSubmit((values) => rejectMutation.mutate(values))}
          footer={
            <>
              <Button type="button" variant="ghost" onClick={() => setRejectOpen(false)}>
                Cancel
              </Button>
              <Button type="submit" variant="destructive" disabled={rejectMutation.isPending}>
                Reject
              </Button>
            </>
          }
        >
          <FormField
            control={rejectForm.control}
            name="reason"
            label="Reason"
            required
            helpText="Recorded on the request and the audit log. Minimum 10 characters."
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
        </FormDialog>
      ) : null}

      {/* Cancel — requester withdraws (no fields → base ConfirmDialog). */}
      <ConfirmDialog
        open={cancelOpen}
        onOpenChange={setCancelOpen}
        title={`Cancel ${subjectLabel}?`}
        description="This withdraws your pending request. You can re-submit from the originating screen."
        confirmLabel="Cancel request"
        destructive
        busy={cancelMutation.isPending}
        onConfirm={() => cancelMutation.mutate()}
      />
    </div>
  );
}
