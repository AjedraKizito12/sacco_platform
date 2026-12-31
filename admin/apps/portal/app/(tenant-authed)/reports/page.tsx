// admin/apps/portal/app/(tenant-authed)/reports/page.tsx
import Link from "next/link";
import { Card } from "@sacco/ui";
import type { StaffPermission } from "@sacco/schemas";
import { getTenantPageContext } from "@/auth/server-page-context";

export const metadata = { title: "Reports" };

const REPORTS: { href: string; label: string; needs?: StaffPermission }[] = [
  { href: "/reports/trial-balance", label: "Trial balance", needs: "reports.financial" },
  { href: "/reports/loan-portfolio", label: "Loan portfolio", needs: "reports.loans" },
  { href: "/reports/income-statement", label: "Income statement", needs: "reports.financial" },
  { href: "/reports/savings-statement", label: "Savings statement", needs: "reports.savings" },
  { href: "/reports/fee-collection", label: "Fee collection", needs: "reports.savings" },
  { href: "/reports/runs", label: "Report runs" },
];

export default async function ReportsIndexPage() {
  const { can } = await getTenantPageContext(
    "reports.financial",
    "reports.loans",
    "reports.savings",
  );
  return (
    <div className="flex flex-col gap-6">
      <h1 className="text-[var(--text-h3)] font-semibold">Reports</h1>
      <Card className="flex flex-col divide-y divide-[var(--border-subtle)] p-2">
        {REPORTS.filter((r) => !r.needs || can(r.needs)).map((r) => (
          <Link
            key={r.href}
            href={r.href}
            className="px-4 py-3 text-[var(--text-link)]"
          >
            {r.label}
          </Link>
        ))}
      </Card>
    </div>
  );
}
