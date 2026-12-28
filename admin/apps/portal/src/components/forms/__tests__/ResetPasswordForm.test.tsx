import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";

let search = "";
vi.mock("next/navigation", () => ({
  useSearchParams: () => new URLSearchParams(search),
}));
const fetchMock = vi.fn();

import { ResetPasswordForm } from "../ResetPasswordForm";

const PASSWORD = "a-brand-new-password";

beforeEach(() => {
  fetchMock.mockReset().mockResolvedValue({ ok: true });
  vi.stubGlobal("fetch", fetchMock);
});
afterEach(() => {
  vi.unstubAllGlobals();
  window.history.replaceState(null, "", "/");
});

function submit() {
  fireEvent.change(screen.getByLabelText(/new password/i), {
    target: { value: PASSWORD },
  });
  fireEvent.change(screen.getByLabelText(/confirm password/i), {
    target: { value: PASSWORD },
  });
  fireEvent.click(screen.getByRole("button", { name: /update password/i }));
}

describe("ResetPasswordForm", () => {
  it("takes the token from the fragment, clears it, and submits it", async () => {
    search = "tenant=acme";
    window.history.replaceState(
      null,
      "",
      "/member/reset-password?tenant=acme#token=payload.signature",
    );
    render(<ResetPasswordForm variant="member" />);
    expect(window.location.hash).toBe("");
    expect(window.location.search).toBe("?tenant=acme");
    expect(screen.queryByLabelText(/reset token/i)).not.toBeInTheDocument();
    submit();
    await screen.findByText(/password updated/i);
    const [url, init] = fetchMock.mock.calls[0] as [
      string,
      { headers: Record<string, string>; body: string },
    ];
    expect(url).toBe("/api/auth/member-reset-password");
    expect(init.headers["x-sacco-tenant-slug"]).toBe("acme");
    expect(JSON.parse(init.body)).toEqual({
      token: "payload.signature",
      new_password: PASSWORD,
      confirm_password: PASSWORD,
    });
  });

  it("still accepts an operator-issued token typed by hand", async () => {
    search = "";
    render(<ResetPasswordForm variant="platform" />);
    fireEvent.change(screen.getByLabelText(/reset token/i), {
      target: { value: "typed.token-value" },
    });
    submit();
    await waitFor(() => expect(fetchMock).toHaveBeenCalled());
    const init = fetchMock.mock.calls[0]?.[1] as { body: string };
    expect(JSON.parse(init.body).token).toBe("typed.token-value");
  });
});
