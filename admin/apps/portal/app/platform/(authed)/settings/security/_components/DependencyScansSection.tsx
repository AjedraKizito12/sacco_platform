import { Card, Count, FormattedDateTime } from "@sacco/ui";
import type { DependencyScan } from "@sacco/schemas";
import { DependencyFindingsTable } from "./DependencyFindingsTable";
import { DependencyScanHistoryTable } from "./DependencyScanHistoryTable";

/**
 * CI's security-scan workflow (npm/pnpm + Python, report-only). Static link —
 * npm results never reach the API; only the daily Python scan is stored.
 */
export const SECURITY_SCAN_WORKFLOW_URL =
  "https://github.com/AjedraKizito12/sacco_platform/actions/workflows/security-scan.yml";

function CiLink() {
  return (
    <a
      href={SECURITY_SCAN_WORKFLOW_URL}
      target="_blank"
      rel="noopener noreferrer"
      className="text-[13px] font-medium text-[var(--text-link)] underline-offset-2 hover:underline"
    >
      View CI security scans (Python + npm) ↗
    </a>
  );
}

/**
 * Dependency-vulnerability visibility (Phase 9). Presentational: the server
 * page fetches `security.listDependencyScans` (contract M) and passes rows in.
 *
 * Advisory descriptions come from external databases and are rendered ONLY as
 * plain JSX text — never dangerouslySetInnerHTML (contract E). pip-audit
 * reports no severity, so none is shown.
 */
export function DependencyScansSection({
  scans,
  loadError = false,
}: {
  scans: DependencyScan[];
  loadError?: boolean;
}) {
  const latest = scans.find((s) => s.ecosystem === "python") ?? null;

  return (
    <section className="flex flex-col gap-4" aria-labelledby="dependency-scans-heading">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <h2 id="dependency-scans-heading" className="text-[var(--text-h5)] font-semibold">
          Dependency vulnerabilities
        </h2>
        <CiLink />
      </div>

      {loadError ? (
        <Card className="p-6 text-[13px] text-[var(--text-secondary)]">
          Couldn&apos;t load dependency scans. Try again shortly.
        </Card>
      ) : latest === null ? (
        <Card className="p-6 text-[13px] text-[var(--text-secondary)]">
          No dependency scan has run yet. The Python environment is audited daily at
          03:00 UTC; results appear here after the first run.
        </Card>
      ) : (
        <>
          <Card className="flex flex-col gap-1 p-6">
            <span className="text-[13px] text-[var(--text-secondary)]">
              Known vulnerabilities in Python dependencies
            </span>
            <span
              data-testid="latest-vulnerability-count"
              className="text-[var(--text-h3)] font-semibold"
            >
              <Count value={latest.vulnerability_count} />
            </span>
            <span className="text-[12px] text-[var(--text-tertiary)]">
              {latest.tool} · last scanned <FormattedDateTime value={latest.scanned_at} />
            </span>
          </Card>

          <div data-testid="dependency-findings" className="flex flex-col gap-2">
            <h3 className="text-[13px] font-semibold text-[var(--text-secondary)]">
              Findings in the latest scan
            </h3>
            <DependencyFindingsTable findings={latest.findings} />
          </div>
        </>
      )}

      {!loadError && scans.length > 0 && (
        <div data-testid="dependency-scan-history" className="flex flex-col gap-2">
          <h3 className="text-[13px] font-semibold text-[var(--text-secondary)]">
            Scan history
          </h3>
          <DependencyScanHistoryTable scans={scans} />
        </div>
      )}
    </section>
  );
}
