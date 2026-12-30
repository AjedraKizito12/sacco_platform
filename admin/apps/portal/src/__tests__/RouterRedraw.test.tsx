// admin/apps/portal/src/__tests__/RouterRedraw.test.tsx
import { Profiler } from "react";
import { act, render } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const router = { refresh: vi.fn() };
vi.mock("next/navigation", () => ({ useRouter: () => router }));

import { RouterRedraw } from "@/components/RouterRedraw";

let respond: (...urls: string[]) => void;
const disconnect = vi.fn();

class FakeObserver {
  constructor(callback: (list: { getEntries: () => { name: string }[] }) => void) {
    respond = (...urls) => callback({ getEntries: () => urls.map((name) => ({ name })) });
  }
  observe = vi.fn();
  disconnect = disconnect;
}

describe("RouterRedraw", () => {
  const onRender = vi.fn();

  beforeEach(() => {
    vi.useFakeTimers();
    vi.stubGlobal("PerformanceObserver", FakeObserver);
    vi.clearAllMocks();
  });
  afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
  });

  const mount = () => {
    const view = render(
      <Profiler id="redraw" onRender={onRender}>
        <RouterRedraw />
      </Profiler>,
    );
    onRender.mockClear();
    return view;
  };

  it("gives React a chance to draw new page data once it has arrived", () => {
    mount();
    respond("http://localhost/members/m1?_rsc=abc");
    act(() => vi.advanceTimersByTime(150));
    expect(onRender).toHaveBeenCalled();
    onRender.mockClear();
    act(() => vi.advanceTimersByTime(5000));
    expect(onRender).toHaveBeenCalled(); // slower pages get later tries
    onRender.mockClear();
    act(() => vi.advanceTimersByTime(60_000));
    expect(onRender).not.toHaveBeenCalled(); // and then it stops
  });

  it("reloads the data when someone goes Back or Forward", () => {
    const view = mount();
    window.dispatchEvent(new PopStateEvent("popstate"));
    act(() => vi.advanceTimersByTime(10));
    expect(router.refresh).toHaveBeenCalledTimes(1);
    view.unmount();
    window.dispatchEvent(new PopStateEvent("popstate"));
    act(() => vi.advanceTimersByTime(10));
    expect(router.refresh).toHaveBeenCalledTimes(1);
  });

  it("ignores other requests, and stops when removed", () => {
    const view = mount();
    respond("http://localhost:8000/members/m1", "http://localhost/logo.svg");
    act(() => vi.advanceTimersByTime(5000));
    expect(onRender).not.toHaveBeenCalled();
    view.unmount();
    expect(disconnect).toHaveBeenCalled();
  });
});

describe("page copies", () => {
  it("are never reused without asking the server", async () => {
    const config = (await import("../../next.config.mjs")).default as {
      experimental?: { staleTimes?: unknown };
    };
    expect(config.experimental?.staleTimes).toEqual({ dynamic: 0, static: 0 });
  });
});
