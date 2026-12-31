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
  usePathname: () => "/member/loans",
}));

import { MemberLoansTable } from "../_components/MemberLoansTable";

describe("MemberLoansTable", () => {
  it("renders a loan row linking to detail", () => {
    render(
      <TenantCurrencyProvider currency="UGX" timeZone="Africa/Kampala">
        <MemberLoansTable
          rows={[
            {
              id: "l1",
              loan_reference: "L-1",
              status: "disbursed",
              outstanding_principal: "1000.00",
              total_owed: "1000.00",
            },
          ]}
        />
      </TenantCurrencyProvider>,
    );
    expect(screen.getByRole("link", { name: "L-1" })).toHaveAttribute(
      "href",
      "/member/loans/l1",
    );
  });
});
