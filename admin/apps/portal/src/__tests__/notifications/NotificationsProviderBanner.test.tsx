import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { NotificationsProviderBanner } from "../../components/NotificationsProviderBanner";

describe("NotificationsProviderBanner", () => {
  it("says delivery is off when nothing is delivered", () => {
    render(
      <NotificationsProviderBanner
        status={{
          email_delivers: false,
          email_event_codes: [],
          email_start_at: null,
          sms_delivers: false,
        }}
      />,
    );
    expect(screen.getByRole("status")).toHaveTextContent(/email delivery is off/i);
  });

  it("lists what is emailed when delivery is on", () => {
    render(
      <NotificationsProviderBanner
        status={{
          email_delivers: true,
          email_event_codes: ["password_reset", "savings_deposit_receipt"],
          email_start_at: "2026-12-28T12:00:00Z",
          sms_delivers: false,
        }}
      />,
    );
    const banner = screen.getByRole("status");
    expect(banner).toHaveTextContent(
      /email delivery is on for: password reset requested, savings deposit receipts\./i,
    );
    expect(banner).toHaveTextContent(/notices created before .*2026.* are not emailed/i);
    expect(banner).toHaveTextContent(/sms delivery is off/i);
  });

  it("does not guess when the status is unavailable", () => {
    render(<NotificationsProviderBanner status={null} />);
    expect(screen.getByRole("status")).toHaveTextContent(/could not be loaded/i);
  });
});
