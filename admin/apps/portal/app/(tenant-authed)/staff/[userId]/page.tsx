import type { ReactNode } from "react";
import { notFound } from "next/navigation";
import { Card, FormattedDate, RelativeTime, StatusBadge } from "@sacco/ui";
import { staffRolesLabel, type StaffRoleOut, type TenantUserOut } from "@sacco/schemas";
import { getTenantPageContext } from "@/auth/server-page-context";
import { StaffMemberActions } from "./_components/StaffMemberActions";
import { StaffRolesForm } from "./_components/StaffRolesForm";

export const metadata = { title: "Staff member" };

function Row({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="flex justify-between gap-4">
      <span className="text-[var(--text-secondary)]">{label}</span>
      <span className="text-right">{children}</span>
    </div>
  );
}

export default async function StaffMemberPage({
  params,
}: {
  params: Promise<{ userId: string }>;
}) {
  const { userId } = await params;
  const { user, resources, can } = await getTenantPageContext("staff.manage");
  const { data } = await (resources.staff.get(userId) as Promise<{
    data?: TenantUserOut;
    error?: unknown;
  }>);
  if (!data) notFound();

  const isSelf = data.id === user.id;
  // Only an admin may change an admin.
  const canEdit = user.is_admin === true || !data.is_admin;
  const canGiveRoles = canEdit && !isSelf && can("staff.manage_roles");
  const { data: roles } = canGiveRoles
    ? await (resources.staff.listRoles() as Promise<{ data?: StaffRoleOut[]; error?: unknown }>)
    : {};

  return (
    <div className="flex flex-col gap-6">
      <h1 className="text-[var(--text-h3)] font-semibold">{data.full_name}</h1>
      <Card className="flex max-w-xl flex-col gap-3 p-6">
        <Row label="Email">{data.email}</Row>
        <Row label="Roles">{staffRolesLabel(data)}</Row>
        <Row label="Status">
          <StatusBadge entity="tenant_user" status={data.is_active ? "active" : "inactive"} />
        </Row>
        <Row label="Last sign-in">
          {data.last_login_at ? <RelativeTime value={data.last_login_at} /> : "Never"}
        </Row>
        <Row label="Added">
          <FormattedDate value={data.created_at} />
        </Row>
      </Card>
      {roles ? (
        <StaffRolesForm
          key={(data.roles ?? []).map((r) => r.id).join()}
          user={data}
          roles={roles}
        />
      ) : null}
      {isSelf ? (
        <p className="text-[var(--text-secondary)]">
          Nobody can change their own roles. Ask another admin.
        </p>
      ) : null}
      {canEdit ? (
        <StaffMemberActions user={data} canMakeAdmin={user.is_admin === true && !isSelf} />
      ) : (
        <p className="text-[var(--text-secondary)]">Only an admin can change another admin.</p>
      )}
    </div>
  );
}
