import type { FetchClient } from "../client";

// Member data exports. Mirrors app/modules/exports/api.py — operator `/exports`
// and member `/member/exports`. Downloads go through Next proxy routes (the
// Bearer token stays server-side), so downloadPath* return the proxy path.

export function exports(api: FetchClient) {
  return {
    // Operator surface
    request: (
      memberId: string,
      body: { export_type: string; format: string; from_date?: string; to_date?: string },
    ) =>
      api.POST("/exports/members/{member_id}" as never, {
        params: { path: { member_id: memberId } },
        body,
      } as never),
    list: (query?: { member_id?: string; status?: string }) =>
      api.GET("/exports" as never, { params: { query } } as never),
    get: (id: string) =>
      api.GET("/exports/{export_id}" as never, {
        params: { path: { export_id: id } },
      } as never),
    cancel: (id: string) =>
      api.DELETE("/exports/{export_id}" as never, {
        params: { path: { export_id: id } },
      } as never),
    downloadPath: (id: string) => `/api/exports/${id}/download`,

    // Member surface
    memberRequest: (body: {
      export_type: string;
      format: string;
      from_date?: string;
      to_date?: string;
    }) => api.POST("/member/exports" as never, { body } as never),
    memberList: () => api.GET("/member/exports" as never),
    memberGet: (id: string) =>
      api.GET("/member/exports/{export_id}" as never, {
        params: { path: { export_id: id } },
      } as never),
    memberCancel: (id: string) =>
      api.DELETE("/member/exports/{export_id}" as never, {
        params: { path: { export_id: id } },
      } as never),
    memberDownloadPath: (id: string) => `/api/member/exports/${id}/download`,
  } as const;
}
