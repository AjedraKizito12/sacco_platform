import type { FetchClient } from "../client";

/** The SACCO admin's decisions on platform support access. */
export function supportAccess(api: FetchClient) {
  const request = (id: string) => ({ params: { path: { request_id: id } } });
  return {
    overview: () => api.GET("/support-access" as never),
    approve: (id: string) =>
      api.POST("/support-access/requests/{request_id}/approve" as never, request(id) as never),
    reject: (id: string) =>
      api.POST("/support-access/requests/{request_id}/reject" as never, request(id) as never),
    end: (id: string) =>
      api.POST("/support-access/sessions/{impersonation_id}/end" as never, {
        params: { path: { impersonation_id: id } },
      } as never),
  } as const;
}
