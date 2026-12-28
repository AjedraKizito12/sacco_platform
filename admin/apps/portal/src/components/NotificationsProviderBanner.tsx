import {
  PORTAL_NOTIFICATION_CATALOG,
  type NotificationDeliveryStatusOut,
} from "@sacco/schemas";
import { FormattedDateTime } from "@sacco/ui";
import { Info } from "lucide-react";

function labelFor(code: string): string {
  return (
    PORTAL_NOTIFICATION_CATALOG.find((row) => row.code === code)?.label ?? code
  );
}

/**
 * Says what the API is configured to deliver. `status` is null when it could
 * not be loaded: say so rather than guess.
 */
export function NotificationsProviderBanner({
  status,
}: {
  status: NotificationDeliveryStatusOut | null;
}) {
  return (
    <div
      role="status"
      className="flex items-center gap-2 rounded-[var(--radius-md)] border border-[var(--border-subtle)] bg-[var(--status-info-bg)] px-4 py-3 text-sm text-[var(--text-primary)]"
    >
      <Info size={16} strokeWidth={1.75} aria-hidden className="shrink-0" />
      <p>
        <BannerText status={status} />
      </p>
    </div>
  );
}

function BannerText({ status }: { status: NotificationDeliveryStatusOut | null }) {
  if (!status) return <>Delivery status could not be loaded.</>;
  const sms = status.sms_delivers ? "SMS delivery is on." : "SMS delivery is off.";
  if (!status.email_delivers) {
    return <>Email delivery is off: notices appear in the portal only. {sms}</>;
  }
  return (
    <>
      Email delivery is on for:{" "}
      {status.email_event_codes.map(labelFor).join(", ") || "no notices"}. Other
      notices appear in the portal only.{" "}
      {status.email_start_at && (
        <>
          Notices created before <FormattedDateTime value={status.email_start_at} />{" "}
          are not emailed.{" "}
        </>
      )}
      {sms}
    </>
  );
}
