import { describe, expect, it, vi } from "vitest";
import { impersonations } from "../resources/impersonations";
import { staff } from "../resources/staff";
import { supportAccess } from "../resources/supportAccess";

function fakeApi() {
  return { GET: vi.fn(), POST: vi.fn(), PATCH: vi.fn(), DELETE: vi.fn() };
}

describe("staff resource", () => {
  it("covers list, create, edit and password reset under /staff", () => {
    const api = fakeApi();
    const r = staff(api as never);
    r.list();
    r.get("u1");
    r.create({ email: "a@b.co", full_name: "Ada", is_admin: false });
    r.patch("u1", { is_active: false });
    r.resetPassword("u1");
    expect(api.GET).toHaveBeenNthCalledWith(1, "/staff");
    expect(api.GET).toHaveBeenNthCalledWith(2, "/staff/{user_id}", {
      params: { path: { user_id: "u1" } },
    });
    expect(api.POST).toHaveBeenNthCalledWith(1, "/staff", {
      body: { email: "a@b.co", full_name: "Ada", is_admin: false },
    });
    expect(api.PATCH).toHaveBeenCalledWith("/staff/{user_id}", {
      params: { path: { user_id: "u1" } },
      body: { is_active: false },
    });
    expect(api.POST).toHaveBeenNthCalledWith(2, "/staff/{user_id}/password-reset", {
      params: { path: { user_id: "u1" } },
    });
  });
});

describe("support access resources", () => {
  it("lets the SACCO decide and end access", () => {
    const api = fakeApi();
    const r = supportAccess(api as never);
    r.overview();
    r.approve("q1");
    r.reject("q1");
    r.end("s1");
    expect(api.GET).toHaveBeenCalledWith("/support-access");
    expect(api.POST.mock.calls.map((c) => c[0])).toEqual([
      "/support-access/requests/{request_id}/approve",
      "/support-access/requests/{request_id}/reject",
      "/support-access/sessions/{impersonation_id}/end",
    ]);
  });

  it("lets a platform user follow and withdraw their own request", () => {
    const api = fakeApi();
    const r = impersonations(api as never);
    r.listRequests("t1");
    r.cancelRequest("q1");
    expect(api.GET).toHaveBeenCalledWith("/platform/impersonations/requests", {
      params: { query: { tenant_id: "t1" } },
    });
    expect(api.POST).toHaveBeenCalledWith(
      "/platform/impersonations/requests/{request_id}/cancel",
      { params: { path: { request_id: "q1" } } },
    );
  });
});
