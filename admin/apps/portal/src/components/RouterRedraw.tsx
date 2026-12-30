"use client";

import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";

// Next.js 15 ships a React build that can fetch a page's new data and then
// never draw it (vercel/next.js#86055; fixed in Next 16.3 by react/react#36134).
// After router.refresh(), or on moving to a page, the old details stay up until
// something else on screen happens to re-render. It only happens in production
// builds, mostly on larger pages under a loading.tsx, such as /members/[id].
//
// Any state update makes React retry the waiting page, so this renders itself
// again shortly after each page-data response arrives. It draws nothing.
// Delete it once the portal is on Next 16.3 or later.
const RETRY_AFTER_MS = [0, 100, 400, 1500];

export function RouterRedraw() {
  const router = useRouter();
  const [, redraw] = useState(0);

  // Back and Forward show the copy Next kept from last time, without asking the
  // server, and later links to that page can reuse the copy too. Balances and
  // statuses must not be old, so reload the data behind it.
  useEffect(() => {
    let timer: ReturnType<typeof setTimeout> | undefined;
    const onPopState = () => {
      clearTimeout(timer);
      // After Next's own handler has moved to the page.
      timer = setTimeout(() => router.refresh(), 0);
    };
    window.addEventListener("popstate", onPopState);
    return () => {
      window.removeEventListener("popstate", onPopState);
      clearTimeout(timer);
    };
  }, [router]);

  useEffect(() => {
    if (typeof PerformanceObserver === "undefined") return;
    const timers = new Set<ReturnType<typeof setTimeout>>();
    const observer = new PerformanceObserver((list) => {
      // Page data is requested with ?_rsc=…; everything else is not ours.
      if (!list.getEntries().some((entry) => /[?&]_rsc=/.test(entry.name))) return;
      for (const delay of RETRY_AFTER_MS) {
        const timer = setTimeout(() => {
          timers.delete(timer);
          redraw((n) => n + 1);
        }, delay);
        timers.add(timer);
      }
    });
    observer.observe({ type: "resource" });
    return () => {
      observer.disconnect();
      timers.forEach(clearTimeout);
    };
  }, []);

  return null;
}
