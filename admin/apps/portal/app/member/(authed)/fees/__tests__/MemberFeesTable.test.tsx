import { describe, it, expect, vi } from "vitest";
import { render, screen } from "@testing-library/react";
import { TenantCurrencyProvider } from "@sacco/ui";

vi.mock("@sacco/ui", async (importActual) => {
  const actual = await importActual<typeof import("@sacco/ui")>();
  return {
    ...actual,
    useTableUrlState: vi.fn().mockReturnValue({
      page: 1,
      pageSize: 25,
      sortColumn: null,
      sortDirection: "asc" as const,
      filters: {},
      density: "default" as const,
      setPage: vi.fn(),
      setPageSize: vi.fn(),
      setSort: vi.fn(),
      setFilter: vi.fn(),
      setFilters: vi.fn(),
      setDensity: vi.fn(),
      reset: vi.fn(),
    }),
  };
});

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn() }),
  useSearchParams: () => new URLSearchParams(),
  usePathname: () => "/member/fees",
}));

import { MemberFeesTable } from "../_components/MemberFeesTable";

describe("MemberFeesTable", () => {
  it("renders a fee row", () => {
    render(
      <TenantCurrencyProvider currency="UGX" timeZone="Africa/Kampala">
        <MemberFeesTable
          rows={[{
            id: "f1", fee_name: "Late payment", loan_reference: "LN-7", amount: "10000.00",
            owed: "2500.00", status: "partially_paid",
          }]}
        />
      </TenantCurrencyProvider>,
    );
    expect(screen.getByText("Late payment")).toBeInTheDocument();
    expect(screen.getByText("Loan LN-7")).toBeInTheDocument();
    expect(screen.getByText(/2,500/)).toBeInTheDocument();
    expect(screen.queryByText(/waived/i)).toBeNull();
  });

  it("says how much of a part-paid fee was waived, and when", () => {
    render(
      <TenantCurrencyProvider currency="UGX" timeZone="Africa/Kampala">
        <MemberFeesTable
          rows={[{
            id: "f1", fee_name: "Card", loan_reference: null, amount: "10000.0000",
            owed: "0", status: "waived",
            waived_amount: "6000.0000", waived_at: "2026-06-25T09:00:00Z",
          }]}
        />
      </TenantCurrencyProvider>,
    );
    const status = screen.getByText(/waived on/).closest("td");
    expect(status).toHaveTextContent(/6,000.*waived on 25 Jun 2026/);
  });
});
