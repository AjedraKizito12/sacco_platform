// admin/apps/portal/src/__tests__/tenant-credit/CancelApplicationButton.test.tsx
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { expect, it, vi } from "vitest";
import { Toaster } from "@sacco/ui";

const refresh = vi.fn();
vi.mock("next/navigation", () => ({ useRouter: () => ({ refresh }) }));

const cancelApplication = vi.fn();
vi.mock("@/auth/use-auth", () => ({
  useAuth: () => ({ resources: { credit: { cancelApplication } } }),
}));

import { CancelApplicationButton } from "../../../app/(tenant-authed)/credit/applications/[id]/_components/CancelApplicationButton";

it("cancels an approved application only with a reason", async () => {
  cancelApplication.mockResolvedValue({ data: { id: "a1" }, error: undefined });
  render(
    <QueryClientProvider client={new QueryClient()}>
      <CancelApplicationButton applicationId="a1" />
      <Toaster />
    </QueryClientProvider>,
  );
  await userEvent.click(screen.getByRole("button", { name: "Cancel application" }));
  await userEvent.click(screen.getByRole("button", { name: /confirm cancellation/i }));
  expect(cancelApplication).not.toHaveBeenCalled();
  await userEvent.type(screen.getByLabelText(/reason/i), "Guarantor left the SACCO");
  await userEvent.click(screen.getByRole("button", { name: /confirm cancellation/i }));
  expect(await screen.findByText(/application cancelled/i)).toBeInTheDocument();
  expect(cancelApplication).toHaveBeenCalledWith("a1", { reason: "Guarantor left the SACCO" });
  expect(refresh).toHaveBeenCalled();
});
