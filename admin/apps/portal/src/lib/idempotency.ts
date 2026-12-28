import { useCallback, useState } from "react";
import {
  SubscriptionPastDueError,
  SubscriptionSuspendedError,
  UnauthorizedError,
} from "@sacco/api-client";
import { toast } from "@sacco/ui";
import { apiErrorMessage } from "@/lib/api-error";

/**
 * The idempotency key for the transaction a form is about to post.
 *
 * Keep the key while the outcome is unknown (double click, timeout, network
 * error), so trying again can't post twice. Call `renew` once the outcome is
 * certain: after a success, or when the server says the key is already taken.
 * A form that stays on the page and keeps a used key tells the user the next
 * transaction was posted when it was not.
 */
export function useIdempotencyKey(): [key: string, renew: () => string] {
  const [key, setKey] = useState(() => crypto.randomUUID() as string);
  const renew = useCallback(() => {
    const next = crypto.randomUUID();
    setKey(next);
    return next;
  }, []);
  return [key, renew];
}

/** The key was already used for a transaction with other details (API 409). */
function isIdempotencyConflict(error: unknown): boolean {
  return (
    typeof error === "object" &&
    error !== null &&
    (error as { code?: unknown }).code === "idempotency_conflict"
  );
}

/**
 * True when the request may or may not have been recorded. A refusal arrives as
 * the parsed API body, or as one of the errors below; any other Error is a
 * network failure, a timeout or a 5xx.
 */
function isUnclear(error: unknown): boolean {
  return (
    error instanceof Error &&
    !(error instanceof SubscriptionPastDueError) &&
    !(error instanceof SubscriptionSuspendedError) &&
    !(error instanceof UnauthorizedError)
  );
}

/**
 * Error toast for a form that posts with an idempotency key.
 *
 * `onConflict` runs when an earlier attempt was in fact recorded with other
 * details: close the form, renew its key and reload the list, so that posting
 * again is a decision the user makes after seeing what is there.
 */
export function toastPostError(
  error: unknown,
  { title, onConflict }: { title: string; onConflict: () => void },
): void {
  if (isIdempotencyConflict(error)) {
    onConflict();
    toast.error("Your earlier entry was already recorded", {
      description:
        "This one, with different details, was not. Check the list before entering it again.",
    });
    return;
  }
  if (isUnclear(error)) {
    toast.error("We couldn't confirm whether this was recorded", {
      description:
        "Submit it again with the same details: it can't be recorded twice. " +
        "To enter something else, reload the page and check the list first.",
    });
    return;
  }
  toast.error(title, { description: apiErrorMessage(error, "Please try again.") });
}
