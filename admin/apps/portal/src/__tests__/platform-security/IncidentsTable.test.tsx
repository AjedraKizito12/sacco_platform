import { render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import type { SecurityIncident } from "@sacco/schemas";

const urlState = {
  page: 1,
  pageSize: 2,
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
};

vi.mock("@sacco/ui", async (importActual) => {
  const actual = await importActual<typeof import("@sacco/ui")>();
  return { ...actual, useTableUrlState: vi.fn(() => urlState) };
});
vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), refresh: vi.fn() }),
  useSearchParams: () => new URLSearchParams(),
  usePathname: () => "/platform/security/incidents",
}));

import { IncidentsTable } from "../../../app/platform/(authed)/security/incidents/_components/IncidentsTable";

function incident(n: number, over: Partial<SecurityIncident> = {}): SecurityIncident {
  return {
    id: `inc-${n}`,
    title: `Incident ${n}`,
    severity: "high",
    status: "open",
    description: "d",
    detected_at: "2026-12-20T14:05:00Z",
    resolved_at: null,
    created_by_platform_user_id: "u1",
    created_at: "2026-12-20T14:10:00Z",
    updated_at: "2026-12-20T14:10:00Z",
    ...over,
  };
}

describe("IncidentsTable", () => {
  it("links each title to its detail page and renders the status badge + severity", () => {
    render(<IncidentsTable incidents={[incident(1, { status: "investigating" })]} />);
    const link = screen.getByRole("link", { name: "Incident 1" });
    expect(link).toHaveAttribute("href", "/platform/security/incidents/inc-1");
    const row = link.closest("tr")!;
    expect(within(row).getByText("Investigating")).toBeInTheDocument();
    expect(within(row).getByText("High")).toBeInTheDocument();
  });

  it("pages client-side over the full list", () => {
    render(<IncidentsTable incidents={[incident(1), incident(2), incident(3)]} />);
    expect(screen.getByText("Incident 1")).toBeInTheDocument();
    expect(screen.getByText("Incident 2")).toBeInTheDocument();
    expect(screen.queryByText("Incident 3")).not.toBeInTheDocument();
  });

  it("shows the empty state", () => {
    render(<IncidentsTable incidents={[]} />);
    expect(screen.getByText("No security incidents")).toBeInTheDocument();
  });

  it("renders titles as plain text (contract E)", () => {
    render(<IncidentsTable incidents={[incident(1, { title: "<img src=x onerror=alert(1)>" })]} />);
    expect(screen.getByText("<img src=x onerror=alert(1)>")).toBeInTheDocument();
    expect(document.querySelector("img")).toBeNull();
  });
});
