import type { ReactNode } from "react";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { TenantCurrencyProvider, Toaster, toast } from "@sacco/ui";
import { identityChanges, type MemberOut } from "@sacco/schemas";

const refresh = vi.fn();
vi.mock("next/navigation", () => ({ useRouter: () => ({ refresh }) }));
const edit = vi.fn();
const requestIdentityChange = vi.fn();
vi.mock("@/auth/use-auth", () => ({
  useAuth: () => ({ resources: { members: { edit, requestIdentityChange } } }),
}));

import { IdentityChangeView } from "../../../app/(tenant-authed)/approvals/[id]/_components/IdentityChangeView";
import {
  CorrectIdentityButton,
  EditContactButton,
} from "../../../app/(tenant-authed)/members/[id]/_components/EditMemberDetails";

const member: MemberOut = {
  id: "m1", member_number: "M-00001", full_name: "Ann", date_of_birth: "1990-01-01",
  gender: "female", phone: "n/a", email: "ann@example.com", physical_address: null,
  national_id_number: "CM-1", id_document_type: null, id_document_number: null,
  id_issued_date: null, id_expiry_date: null, next_of_kin_name: null, next_of_kin_phone: null,
  occupation: "Farmer", status: "active", portal_enabled: true, joined_at: null,
  created_at: "2026-01-01T00:00:00Z", updated_at: "2026-01-01T00:00:00Z",
};

function show(ui: ReactNode) {
  render(
    <QueryClientProvider client={new QueryClient()}>
      <TenantCurrencyProvider currency="UGX" timeZone="Africa/Kampala">
        {ui}
      </TenantCurrencyProvider>
      <Toaster />
    </QueryClientProvider>,
  );
}

async function retype(label: RegExp, value: string) {
  const box = screen.getByLabelText(label);
  await userEvent.clear(box);
  if (value) await userEvent.type(box, value);
}

beforeEach(() => {
  vi.clearAllMocks();
  toast.dismiss();
});

describe("EditContactButton", () => {
  async function open() {
    show(<EditContactButton member={member} />);
    await userEvent.click(screen.getByRole("button", { name: "Edit contact details" }));
  }

  it("sends only what changed, with what was seen, and mentions a shared phone", async () => {
    edit.mockResolvedValue({ data: { member, same_phone: ["M-00002"] } });
    await open();
    // "n/a" breaks today's phone rule, but nobody touched it.
    await retype(/occupation/i, "");
    await retype(/next of kin phone/i, "0700 000 002");
    await userEvent.click(screen.getByRole("button", { name: "Save" }));
    expect(await screen.findByText(/also on M-00002/)).toBeInTheDocument();
    expect(edit).toHaveBeenCalledWith("m1", {
      values: { next_of_kin_phone: "0700 000 002", occupation: null },
      seen: { next_of_kin_phone: null, occupation: "Farmer" },
    });
    expect(refresh).toHaveBeenCalled();
  });

  it("checks a new phone number, and sends nothing when nothing changed", async () => {
    await open();
    await retype(/^phone/i, "call me");
    await userEvent.click(screen.getByRole("button", { name: "Save" }));
    expect(await screen.findByText(/valid phone number/i)).toBeInTheDocument();
    await retype(/^phone/i, "n/a");
    await userEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(edit).not.toHaveBeenCalled();
  });

  it("keeps the form open and says why when someone else got there first", async () => {
    edit.mockResolvedValue({ error: { detail: "The member's occupation was changed since" } });
    await open();
    await retype(/occupation/i, "Trader");
    await userEvent.click(screen.getByRole("button", { name: "Save" }));
    expect(await screen.findByText(/occupation was changed since/)).toBeInTheDocument();
    expect(screen.getByRole("dialog")).toBeInTheDocument();
  });
});

describe("CorrectIdentityButton", () => {
  it("needs a reason and a confirmation, and retries with the same key", async () => {
    requestIdentityChange.mockResolvedValue({ error: { detail: "Member M-00002 already has this" } });
    show(<CorrectIdentityButton member={member} />);
    await userEvent.click(screen.getByRole("button", { name: "Request correction" }));
    const submit = () =>
      userEvent.click(
        within(screen.getByRole("dialog")).getByRole("button", { name: "Request correction" }),
      );
    await retype(/full name/i, "Ann Akello");
    await submit();
    expect(await screen.findByText(/at least 10 characters/i)).toBeInTheDocument();
    await retype(/reason/i, "Matches the ID card");
    await submit();
    expect(await screen.findByText(/create an approval request, not execute/i)).toBeInTheDocument();
    expect(requestIdentityChange).not.toHaveBeenCalled();
    const confirm = screen.getByRole("button", { name: /create approval request/i });
    await userEvent.click(confirm);
    expect(await screen.findByText(/already has this/)).toBeInTheDocument();
    requestIdentityChange.mockResolvedValue({ data: {} });
    await waitFor(() => expect(confirm).toBeEnabled());
    await userEvent.click(confirm);
    expect(await screen.findByText(/pending approval/i)).toBeInTheDocument();
    const [first, second] = requestIdentityChange.mock.calls;
    expect(first).toEqual(second);
    expect(first).toEqual(["m1", {
      values: { full_name: "Ann Akello" }, seen: { full_name: "Ann" },
      reason: "Matches the ID card", idempotency_key: expect.any(String),
    }]);
  });
});

describe("IdentityChangeView", () => {
  it("shows old and new side by side in plain words", () => {
    const payload = {
      member_id: "m1", member: "Ann", member_number: "M-00001", reason: "Seen the passport",
      changes: [
        { field: "id_document_type", before: null, after: "passport" },
        { field: "email", before: "ann@example.com", after: "new@example.com" },
      ],
    };
    show(<IdentityChangeView payload={payload} changes={identityChanges(payload)!} />);
    const [, type, email] = screen.getAllByRole("row");
    expect(type).toHaveTextContent("ID document type—Passport");
    expect(email).toHaveTextContent("Emailann@example.comnew@example.com");
    expect(screen.getByText(/signs this member out/)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /Ann/ })).toHaveAttribute("href", "/members/m1");
  });

  it("leaves a payload it can't read to the plain view", () => {
    expect(identityChanges({ changes: "x" })).toBeNull();
  });
});
