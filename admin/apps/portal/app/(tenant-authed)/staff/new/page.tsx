import { getTenantPageContext, requireSaccoAdmin } from "@/auth/server-page-context";
import { AddStaffForm } from "./_components/AddStaffForm";

export const metadata = { title: "Add staff member" };

export default async function NewStaffPage() {
  const { user, slug } = await getTenantPageContext();
  requireSaccoAdmin(user);
  return <AddStaffForm slug={slug} />;
}
