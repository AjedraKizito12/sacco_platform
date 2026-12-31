import { beforeEach, describe, expect, it, vi } from "vitest";

const listTypes = vi.fn().mockResolvedValue({ data: [] });
const listAssessments = vi.fn().mockResolvedValue({ data: [] });
vi.mock("@/auth/server-page-context", () => ({
  getTenantPageContext: async () => ({
    user: { is_admin: true },
    resources: { fees: { listTypes, listAssessments } },
  }),
}));

import FeeAssessmentsPage from "../../../app/(tenant-authed)/fees/assessments/page";
import FeeTypesPage from "../../../app/(tenant-authed)/fees/types/page";

describe("fee pages", () => {
  beforeEach(() => listTypes.mockClear());

  it("lists fees that are switched off, so they can be switched on again", async () => {
    await FeeTypesPage();
    expect(listTypes).toHaveBeenCalledWith({ include_inactive: true });
  });

  it("names the fee on assessments made before it was switched off", async () => {
    await FeeAssessmentsPage();
    expect(listTypes).toHaveBeenCalledWith({ include_inactive: true });
  });
});
