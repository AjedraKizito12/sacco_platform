import { render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

vi.mock("@sacco/ui", async (importActual) => {
  const actual = await importActual<typeof import("@sacco/ui")>();
  return {
    ...actual,
    useTableUrlState: vi.fn().mockReturnValue({
      page: 1,
      pageSize: 25,
      sortColumn: null,
      sortDirection: "desc" as const,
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

import {
  DependencyScansSection,
  SECURITY_SCAN_WORKFLOW_URL,
} from "../../../app/platform/(authed)/settings/security/_components/DependencyScansSection";
import type { DependencyScan } from "@sacco/schemas";

const XSS = "<img src=x onerror=alert(1)>";

const latest: DependencyScan = {
  id: "s2",
  ecosystem: "python",
  tool: "pip-audit",
  vulnerability_count: 2,
  findings: [
    {
      package: "aiohttp",
      installed_version: "3.11.10",
      fix_versions: ["3.13.4"],
      advisory_id: "PYSEC-2026-2097",
      description: XSS,
    },
    {
      package: "jinja2",
      installed_version: "3.1.4",
      fix_versions: [],
      advisory_id: "GHSA-xxxx",
      description: "**Bold?** <script>alert(2)</script>",
    },
  ],
  scanned_at: "2026-12-26T03:00:00Z",
  created_at: "2026-12-26T03:00:01Z",
};

const older: DependencyScan = {
  ...latest,
  id: "s1",
  vulnerability_count: 5,
  findings: [],
  scanned_at: "2026-12-25T03:00:00Z",
  created_at: "2026-12-25T03:00:01Z",
};

describe("DependencyScansSection", () => {
  it("shows the latest Python vulnerability count via <Count>", () => {
    render(<DependencyScansSection scans={[latest, older]} />);
    const tile = screen.getByTestId("latest-vulnerability-count");
    expect(tile.querySelector('[data-value="2"]')).not.toBeNull();
  });

  it("picks the newest python scan even when other ecosystems are present", () => {
    const npm = { ...latest, id: "n1", ecosystem: "npm", vulnerability_count: 99 };
    render(<DependencyScansSection scans={[npm, latest, older]} />);
    const tile = screen.getByTestId("latest-vulnerability-count");
    expect(tile.querySelector('[data-value="2"]')).not.toBeNull();
    expect(tile.querySelector('[data-value="99"]')).toBeNull();
  });

  it("renders advisory descriptions as plain text, never as HTML (contract E)", () => {
    const { container } = render(<DependencyScansSection scans={[latest]} />);
    // The literal string is visible…
    expect(screen.getByText(XSS)).toBeInTheDocument();
    expect(screen.getByText("**Bold?** <script>alert(2)</script>")).toBeInTheDocument();
    // …but no element was created from it.
    expect(container.querySelector("img")).toBeNull();
    expect(container.querySelector("script")).toBeNull();
    expect(container.querySelector("strong")).toBeNull();
  });

  it("lists each finding with package, installed version, advisory and fix", () => {
    render(<DependencyScansSection scans={[latest]} />);
    const findings = screen.getByTestId("dependency-findings");
    expect(within(findings).getByText("aiohttp")).toBeInTheDocument();
    expect(within(findings).getByText("3.11.10")).toBeInTheDocument();
    expect(within(findings).getByText("PYSEC-2026-2097")).toBeInTheDocument();
    expect(within(findings).getByText("3.13.4")).toBeInTheDocument();
    expect(within(findings).getByText("No fix yet")).toBeInTheDocument();
  });

  it("renders scan history rows", () => {
    render(<DependencyScansSection scans={[latest, older]} />);
    const history = screen.getByTestId("dependency-scan-history");
    expect(within(history).getAllByRole("row").length).toBeGreaterThanOrEqual(3); // header + 2
    expect(history.querySelector('[data-value="5"]')).not.toBeNull();
  });

  it("links to the CI security-scan runs (static href, nothing fetched)", () => {
    render(<DependencyScansSection scans={[latest]} />);
    const link = screen.getByRole("link", { name: /ci security scans/i });
    expect(link).toHaveAttribute("href", SECURITY_SCAN_WORKFLOW_URL);
    expect(link).toHaveAttribute("rel", expect.stringContaining("noopener"));
    expect(SECURITY_SCAN_WORKFLOW_URL).toMatch(
      /^https:\/\/github\.com\/.+\/actions\/workflows\/security-scan\.yml$/,
    );
  });

  it("explains the empty state before the first scan has run", () => {
    render(<DependencyScansSection scans={[]} />);
    expect(screen.getByText(/no dependency scan has run yet/i)).toBeInTheDocument();
    expect(screen.queryByTestId("latest-vulnerability-count")).toBeNull();
  });

  it("shows a load error distinctly from 'no scans yet'", () => {
    render(<DependencyScansSection scans={[]} loadError />);
    expect(screen.getByText(/couldn.t load dependency scans/i)).toBeInTheDocument();
    expect(screen.queryByText(/no dependency scan has run yet/i)).toBeNull();
  });
});
