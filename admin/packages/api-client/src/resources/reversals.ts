import type { FetchClient } from "../client";

export function reversals(api: FetchClient) {
  return {
    request: (body: Record<string, unknown>) =>
      api.POST("/reversals" as never, { body } as never),
  } as const;
}
