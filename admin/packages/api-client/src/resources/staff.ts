import type { FetchClient } from "../client";

export interface RoleBody {
  name: string;
  description: string | null;
  permissions: string[];
}

/** The SACCO's own staff and the roles it gives them. */
export function staff(api: FetchClient) {
  const user = (id: string) => ({ params: { path: { user_id: id } } });
  const role = (id: string) => ({ params: { path: { role_id: id } } });
  return {
    list: () => api.GET("/staff" as never),
    get: (id: string) => api.GET("/staff/{user_id}" as never, user(id) as never),
    create: (body: {
      email: string;
      full_name: string;
      is_admin: boolean;
      role_ids?: string[] | undefined;
    }) =>
      api.POST("/staff" as never, { body } as never),
    patch: (
      id: string,
      body: { full_name?: string; is_active?: boolean; is_admin?: boolean },
    ) => api.PATCH("/staff/{user_id}" as never, { ...user(id), body } as never),
    setRoles: (id: string, role_ids: string[]) =>
      api.PUT("/staff/{user_id}/roles" as never, { ...user(id), body: { role_ids } } as never),
    resetPassword: (id: string) =>
      api.POST("/staff/{user_id}/password-reset" as never, user(id) as never),

    listRoles: () => api.GET("/staff-roles" as never),
    listPermissions: () => api.GET("/staff-roles/permissions" as never),
    getRole: (id: string) => api.GET("/staff-roles/{role_id}" as never, role(id) as never),
    createRole: (body: RoleBody) => api.POST("/staff-roles" as never, { body } as never),
    patchRole: (id: string, body: Partial<RoleBody>) =>
      api.PATCH("/staff-roles/{role_id}" as never, { ...role(id), body } as never),
    deleteRole: (id: string) => api.DELETE("/staff-roles/{role_id}" as never, role(id) as never),
  } as const;
}
