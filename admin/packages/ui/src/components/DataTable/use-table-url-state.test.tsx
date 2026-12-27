/**
 * Tests for useTableUrlState.
 *
 * nuqs is a direct dependency of @sacco/ui, so NuqsTestingAdapter is available.
 * We use hasMemory=true so that URL updates are persisted across re-renders,
 * matching real browser behaviour.
 */
import { renderHook, act } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { withNuqsTestingAdapter } from "nuqs/adapters/testing";
import { useTableUrlState } from "./use-table-url-state";

const wrapper = withNuqsTestingAdapter({ hasMemory: true });

describe("useTableUrlState – setFilter resets page", () => {
  it("resets page to 1 when a filter is applied while on page > 1", () => {
    const { result } = renderHook(
      () => useTableUrlState({ filterKeys: ["status"] }),
      { wrapper },
    );

    // Navigate to page 3 first.
    act(() => {
      result.current.setPage(3);
    });
    expect(result.current.page).toBe(3);

    // Applying a filter must reset page to 1.
    act(() => {
      result.current.setFilter("status", "failed");
    });
    expect(result.current.page).toBe(1);
    expect(result.current.filters["status"]).toBe("failed");
  });
});

describe("useTableUrlState – shallow:false (server-side mode)", () => {
  it("still tracks page/sort/filter state when shallow is false", () => {
    const { result } = renderHook(
      () =>
        useTableUrlState({
          shallow: false,
          defaultSort: { column: "occurred_at", direction: "desc" },
          filterKeys: ["table_name"],
        }),
      { wrapper },
    );

    act(() => {
      result.current.setPage(2);
    });
    expect(result.current.page).toBe(2);

    act(() => {
      result.current.setFilter("table_name", "tenants");
    });
    // Applying a filter resets page to 1 and records the value.
    expect(result.current.page).toBe(1);
    expect(result.current.filters["table_name"]).toBe("tenants");
  });
});

describe("useTableUrlState – setFilters (batch) resets page", () => {
  it("resets page to 1 when batch filters are applied while on page > 1", () => {
    const { result } = renderHook(
      () => useTableUrlState({ filterKeys: ["status", "type"] }),
      { wrapper },
    );

    // Navigate to page 3 first.
    act(() => {
      result.current.setPage(3);
    });
    expect(result.current.page).toBe(3);

    // Batch-applying filters must also reset page to 1.
    act(() => {
      result.current.setFilters({ status: "failed", type: null });
    });
    expect(result.current.page).toBe(1);
    expect(result.current.filters["status"]).toBe("failed");
  });
});

describe("useTableUrlState – paramPrefix (two tables on one page)", () => {
  it("keeps prefixed tables independent and writes prefixed URL keys", async () => {
    const updates: string[] = [];
    const prefixedWrapper = withNuqsTestingAdapter({
      hasMemory: true,
      onUrlUpdate: (e) => updates.push(e.queryString),
    });
    const { result } = renderHook(
      () => ({
        keys: useTableUrlState({ filterKeys: ["status"] }),
        scans: useTableUrlState({ paramPrefix: "scans_", filterKeys: ["status"] }),
      }),
      { wrapper: prefixedWrapper },
    );

    act(() => {
      result.current.scans.setPage(3);
    });
    expect(result.current.scans.page).toBe(3);
    expect(result.current.keys.page).toBe(1); // the unprefixed table is untouched

    act(() => {
      result.current.scans.setFilter("status", "open");
    });
    expect(result.current.scans.filters["status"]).toBe("open");
    expect(result.current.keys.filters["status"]).toBeUndefined();

    // nuqs flushes URL writes asynchronously.
    await vi.waitFor(() => expect(updates.at(-1) ?? "").toContain("scans_f_status=open"));
    const last = updates.at(-1) ?? "";
    expect(last).not.toMatch(/(^|[?&])page=/);
    expect(last).not.toMatch(/(^|[?&])f_status=/);
  });

  it("leaves the unprefixed URL keys exactly as before", async () => {
    const updates: string[] = [];
    const plainWrapper = withNuqsTestingAdapter({
      hasMemory: true,
      onUrlUpdate: (e) => updates.push(e.queryString),
    });
    const { result } = renderHook(() => useTableUrlState(), { wrapper: plainWrapper });
    act(() => {
      result.current.setPage(2);
    });
    await vi.waitFor(() => expect(updates.at(-1) ?? "").toMatch(/(^|[?&])page=2/));
  });
});
