/**
 * The health report: freezes, tab milestones and failed calls, batched.
 */

import { afterEach, describe, expect, it, vi } from "vitest";

vi.mock("./api", () => ({ BASE: "/api/v1" }));

import { _reset, BATCH_MS, blame, flush, watchHealth } from "./health";
import { noteRequest, settle } from "./requests";

type Observe = (list: { getEntries: () => unknown[] }) => void;
let observe: Observe | undefined;

function browser(opts: { observer?: boolean; onLine?: boolean } = {}) {
  const posts: {
    url: string;
    body: { events: Record<string, unknown>[]; bundle: string };
  }[] = [];
  observe = undefined;
  vi.stubGlobal("fetch", (url: string, init: { body: string }) => {
    posts.push({ url, body: JSON.parse(init.body) });
    return Promise.resolve({});
  });
  class Observer {
    static supportedEntryTypes =
      opts.observer === false ? [] : ["long-animation-frame"];
    constructor(cb: Observe) {
      observe = cb;
    }
    observe() {}
  }
  vi.stubGlobal("window", {
    location: { pathname: "/portfolio/tax" },
    addEventListener: () => undefined,
    PerformanceObserver: Observer,
  });
  vi.stubGlobal("document", {
    addEventListener: () => undefined,
    getElementsByTagName: () => ({ length: 321 }),
    querySelector: () => null,
    visibilityState: "visible",
  });
  vi.stubGlobal("navigator", { hardwareConcurrency: 8, onLine: opts.onLine ?? true });
  vi.stubGlobal("performance", {
    now: () => 1000,
    memory: { usedJSHeapSize: 120e6, jsHeapSizeLimit: 2000e6 },
  });
  return posts;
}

const frame = (duration: number, extra: Record<string, unknown> = {}) => ({
  duration,
  startTime: 5000,
  blockingDuration: duration - 50,
  ...extra,
});

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
  _reset();
});

describe("freezes", () => {
  it("report a second-long block with who is blamed and how big the page was", () => {
    const posts = browser();
    watchHealth();
    observe!({
      getEntries: () => [
        frame(2400, {
          scripts: [
            { duration: 300, invoker: "a", sourceFunctionName: "small" },
            {
              duration: 1900,
              invoker: "click",
              sourceFunctionName: "sort",
              sourceURL: "https://x/assets/app-1.js?v=2",
            },
          ],
        }),
      ],
    });
    flush();
    const [post] = posts;
    expect(post!.url).toBe("/api/v1/client-health");
    const [freeze] = post!.body.events;
    expect(freeze).toMatchObject({
      kind: "freeze",
      where: "portfolio",
      ms: 2400,
      dom_nodes: 321,
      heap_mb: 120,
      cores: 8,
      index: 1,
    });
    expect((freeze!.scripts as string[])[0]).toBe("click → sort @ app-1.js (1900ms)");
  });

  it("skip short frames and a paused renderer, and stop after a few", () => {
    const posts = browser();
    watchHealth();
    observe!({
      getEntries: () => [
        frame(400),
        frame(5000, { blockingDuration: 0 }),
        ...Array.from({ length: 30 }, () => frame(1500)),
      ],
    });
    flush();
    const sent = posts.flatMap((p) => p.body.events);
    expect(sent).toHaveLength(10);
  });

  it("go out together after a moment, not one post each", () => {
    vi.useFakeTimers();
    const posts = browser();
    watchHealth();
    observe!({ getEntries: () => [frame(1200)] });
    observe!({ getEntries: () => [frame(1300)] });
    expect(posts).toHaveLength(0);
    vi.advanceTimersByTime(BATCH_MS);
    expect(posts).toHaveLength(1);
    expect(posts[0]!.body.events).toHaveLength(2);
  });

  it("names nothing when the browser has no frame timing", () => {
    const posts = browser({ observer: false });
    watchHealth();
    flush();
    expect(observe).toBeUndefined();
    expect(posts).toHaveLength(0);
  });
});

describe("blame", () => {
  it("keeps the three longest, longest first", () => {
    const scripts = [1, 5, 3, 4].map((duration) => ({
      duration,
      invoker: `i${duration}`,
    }));
    expect(blame({ scripts } as never).map((s) => s.slice(0, 2))).toEqual([
      "i5",
      "i4",
      "i3",
    ]);
  });
});

describe("calls that hung or never arrived", () => {
  it("settle: only the slow or the failed are worth a report", () => {
    expect(settle(300)).toBeUndefined();
    expect(settle(9000)).toBe("slow");
    expect(settle(300, "network")).toBe("network");
  });

  it("are reported once per call and outcome, not while offline", () => {
    const posts = browser();
    watchHealth();
    const note = {
      method: "GET",
      url: "/api/v1/portfolio?x=1",
      ms: 9100,
      outcome: "slow" as const,
    };
    noteRequest(note);
    noteRequest(note);
    flush();
    expect(posts.flatMap((p) => p.body.events)).toEqual([
      {
        kind: "request",
        where: "portfolio",
        method: "GET",
        path: "/portfolio?x=1",
        ms: 9100,
        outcome: "slow",
      },
    ]);

    _reset();
    const offline = browser({ onLine: false });
    watchHealth();
    noteRequest({ ...note, outcome: "network" });
    flush();
    expect(offline).toHaveLength(0);
  });
});
