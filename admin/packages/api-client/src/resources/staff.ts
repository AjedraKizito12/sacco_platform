import type { FetchClient } from "../client";

/** The SACCO's own staff. SACCO admin only. */
export function staff(api: FetchClient) {
  const user = (id: string) => ({ params: { path: { user_id: id } } });
  return {
    list: () => api.GET("/staff" as never),
    get: (id: string) => api.GET("/staff/{user_id}" as never, user(id) as never),
    create: (body: { email: string; full_name: string; is_admin: boolean }) =>
      api.POST("/staff" as never, { body } as never),
    patch: (
      id: string,
      body: { full_name?: string; is_active?: boolean; is_admin?: boolean },
    ) => api.PATCH("/staff/{user_id}" as never, { ...user(id), body } as never),
    resetPassword: (id: string) =>
      api.POST("/staff/{user_id}/password-reset" as never, user(id) as never),
  } as const;
}
