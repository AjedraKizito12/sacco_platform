import type { NotificationDeliveryStatusOut } from "@sacco/schemas";
import type { getPlatformPageContext } from "@/auth/server-page-context";

type Resources = Awaited<ReturnType<typeof getPlatformPageContext>>["resources"];

/** Null on failure: the banner is informational and must not break its page. */
export async function loadDeliveryStatus(
  resources: Resources,
): Promise<NotificationDeliveryStatusOut | null> {
  try {
    // Typed Promise<never> (as-never paths); cast to the real shape.
    const { data } = await (resources.notifications.deliveryStatus() as Promise<{
      data?: NotificationDeliveryStatusOut;
    }>);
    return data ?? null;
  } catch {
    return null;
  }
}
