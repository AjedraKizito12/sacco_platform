import { describe, expect, it } from "vitest";
import { render, screen, within } from "@testing-library/react";
import { TenantCurrencyProvider } from "@sacco/ui";
import {
  ApplicationProgress,
  type ApplicationDetail,
} from "../[id]/_components/ApplicationProgress";

const base: ApplicationDetail = {
  id: "app-1",
  status: "under_review",
  requested_amount: "1000.00",
  requested_term_periods: 12,
  approved_amount: null,
  approved_term_periods: null,
  rejection_reason: null,
  reviewed_at: "2026-06-29T10:00:00Z",
  decided_at: null,
};

function renderProgress(application: ApplicationDetail) {
  return render(
    <TenantCurrencyProvider currency="UGX" timeZone="Africa/Kampala">
      <ApplicationProgress application={application} />
    </TenantCurrencyProvider>,
  );
}

describe("ApplicationProgress", () => {
  it("renders the progress stepper for an in-flight application", () => {
    renderProgress(base);
    // "Under review" appears twice by design: the status badge next to the
    // heading and the stepper's step label. Assert each one where it lives.
    const progress = screen.getByRole("list", { name: /progress/i });
    const current = progress.querySelector('[aria-current="step"]');
    expect(current).not.toBeNull();
    expect(within(current as HTMLElement).getByText("Under review")).toBeInTheDocument();
    const heading = screen.getByRole("heading", { name: /loan application/i });
    expect(within(heading.parentElement as HTMLElement).getByText("Under Review")).toBeInTheDocument();
  });

  it("shows the rejection reason for a rejected application", () => {
    renderProgress({
      ...base,
      status: "rejected",
      rejection_reason: "Insufficient savings history",
      decided_at: "2026-06-29T12:00:00Z",
    });
    expect(screen.getByText(/insufficient savings history/i)).toBeInTheDocument();
  });
});
