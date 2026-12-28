import type { Middleware } from "openapi-fetch";
import type { TokenStore } from "../token-store";
import { UnauthorizedError } from "../errors";

type RefreshResult =
  | { status: "renewed"; token: string }
  | { status: "ended" }
  | { status: "unavailable" };

const RESULT_MESSAGE = {
  ended: "Your session has ended. Please sign in again.",
  unavailable: "We couldn't renew your sign-in. Please try again.",
} as const;

/**
 * 401-refresh-once. If a request 401s, we issue a single refresh call,
 * update the token store, and retry the original request once. If the
 * retry also 401s, we throw UnauthorizedError.
 *
 * Two refresh paths:
 *   - Body-backed: tokenStore.getRefreshToken() returns the token string —
 *     posted as JSON to the refresh endpoint. Used by tests and any future
 *     non-cookie consumer.
 *   - Cookie-backed: tokenStore.getRefreshToken() returns null — POST with
 *     no body and credentials: "include" so the httpOnly refresh cookie
 *     attaches. This is the Next.js auth-shell path (sub-plan 07).
 *
 * Only a refresh refused with 401 means the session is over; that calls
 * tokenStore.onSessionExpired(). An outage must not sign anyone out.
 *
 * The retry is a copy of the first request, so it carries the same body and
 * Idempotency-Key. A 401 is answered before anything is recorded, so a payment
 * resent this way is posted once.
 *
 * Concurrent 401s coalesce on the same in-flight promise — if 10 calls
 * all 401 in the same second, only one refresh call goes out.
 */
export function refreshMiddleware(
  tokenStore: TokenStore,
  baseUrl: string,
): Middleware {
  let pending: Promise<RefreshResult> | null = null;
  // Sending a request consumes its body, so keep an unsent copy for the retry.
  const unsent = new WeakMap<Request, Request>();

  async function refresh(): Promise<RefreshResult> {
    const refreshToken = tokenStore.getRefreshToken();
    const path = tokenStore.getRefreshEndpoint();
    const endpoint = /^https?:\/\//.test(path) ? path : `${baseUrl}${path}`;
    let r: Response;
    try {
      r = await fetch(endpoint, {
        method: "POST",
        credentials: "include",
        ...(refreshToken === null
          ? {}
          : {
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify({ refresh_token: refreshToken }),
            }),
      });
    } catch {
      return { status: "unavailable" };
    }
    if (r.status === 401) {
      tokenStore.setAccessToken(null);
      tokenStore.onSessionExpired?.();
      return { status: "ended" };
    }
    if (!r.ok) return { status: "unavailable" };
    const data = (await r.json().catch(() => null)) as {
      access_token?: string;
    } | null;
    if (!data?.access_token) return { status: "unavailable" };
    tokenStore.setAccessToken(data.access_token);
    return { status: "renewed", token: data.access_token };
  }

  function refreshOnce(): Promise<RefreshResult> {
    pending ??= refresh().finally(() => {
      pending = null;
    });
    return pending;
  }

  return {
    // Registered last, so the copy already has every header the others add.
    async onRequest({ request }) {
      unsent.set(request, request.clone());
      return request;
    },
    async onResponse({ request, response }) {
      if (response.status !== 401) return response;
      const result = await refreshOnce();
      if (result.status !== "renewed") {
        throw new UnauthorizedError(RESULT_MESSAGE[result.status]);
      }
      const retry = unsent.get(request) ?? new Request(request);
      retry.headers.set("Authorization", `Bearer ${result.token}`);
      const retryResponse = await fetch(retry);
      if (retryResponse.status === 401) {
        throw new UnauthorizedError();
      }
      return retryResponse;
    },
  };
}
