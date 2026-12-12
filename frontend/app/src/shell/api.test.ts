/**
 * The GET memo in `api.ts`: what may answer from memory, and what must not.
 *
 * Node only, like the other shell tests — `fetch` is stubbed, no DOM.
 */

import { afterEach, describe, expect, expectTypeOf, it, vi } from "vitest";
import type { InvestorPlan } from "../api.gen";
import {
  ApiError,
  Cancelled,
  TIMEOUT_MS,
  forgetUnder,
  get,
  invalidate,
  isTransient,
  scoped,
  seed,
  send,
  withMemo,
  writesBook,
} from "./api";
import { onReloadAll } from "./resume";
import { onRequestNote, type Note } from "./requests";
import { isRefreshing, resetFreshness, staleSince } from "./freshness";

function ok(body: unknown): Response {
  return {
    ok: true,
    status: 200,
    headers: new Headers(),
    json: async () => body,
  } as unknown as Response;
}

describe("get memo", () => {
  afterEach(() => {
    invalidate();
    vi.unstubAllGlobals();
  });

  it("shares one request across memoized callers", async () => {
    const stub = vi.fn(async () => ok({ n: 1 }));
    vi.stubGlobal("fetch", stub);
    const [a, b] = await Promise.all([
      withMemo(() => get("/x")),
      withMemo(() => get("/x")),
    ]);
    expect(a).toEqual({ n: 1 });
    expect(b).toEqual({ n: 1 });
    expect(stub).toHaveBeenCalledTimes(1);
    await withMemo(() => get("/x"));
    expect(stub).toHaveBeenCalledTimes(1);
  });

  it("keys on the query as well as the path", async () => {
    const stub = vi.fn(async () => ok({}));
    vi.stubGlobal("fetch", stub);
    await withMemo(() => get("/x", { window: "day" }));
    await withMemo(() => get("/x", { window: "week" }));
    expect(stub).toHaveBeenCalledTimes(2);
  });

  it("an answer the document carried is read before the server is asked", async () => {
    const stub = vi.fn(async () => ok({ live: true }));
    vi.stubGlobal("fetch", stub);
    seed("/me", { kind: "guest" });
    expect(await withMemo(() => get("/me"))).toEqual({ kind: "guest" });
    expect(stub).not.toHaveBeenCalled();
    // Outside the memo — a reload — the server is asked as ever.
    expect(await get("/me")).toEqual({ live: true });
    expect(stub).toHaveBeenCalledTimes(1);
  });

  it("a get outside withMemo always reaches the server", async () => {
    const stub = vi.fn(async () => ok({}));
    vi.stubGlobal("fetch", stub);
    await get("/x");
    await get("/x");
    expect(stub).toHaveBeenCalledTimes(2);
  });

  it("a write drops the memo", async () => {
    const stub = vi.fn(async () => ok({}));
    vi.stubGlobal("fetch", stub);
    await withMemo(() => get("/x"));
    await send("POST", "/y", {});
    await withMemo(() => get("/x"));
    expect(stub).toHaveBeenCalledTimes(3);
  });

  it("a write that names what it touches drops only that", async () => {
    const stub = vi.fn(async () => ok({}));
    vi.stubGlobal("fetch", stub);
    await withMemo(() => get("/prefs"));
    await withMemo(() => get("/prefs", { lang: "es" }));
    await withMemo(() => get("/me"));
    await send("PATCH", "/prefs", { chat_panel_open: true }, { touches: ["/prefs"] });
    await withMemo(() => get("/me"));
    expect(stub).toHaveBeenCalledTimes(4);
    await withMemo(() => get("/prefs"));
    await withMemo(() => get("/prefs", { lang: "es" }));
    expect(stub).toHaveBeenCalledTimes(6);
  });

  it("a write that touches nothing keeps the memo whole", async () => {
    const stub = vi.fn(async () => ok({}));
    vi.stubGlobal("fetch", stub);
    await withMemo(() => get("/x"));
    await send<void>("POST", "/feedback", {}, { touches: [] });
    await withMemo(() => get("/x"));
    expect(stub).toHaveBeenCalledTimes(2);
  });

  it("forgetUnder drops every entry under a path, query included", async () => {
    const stub = vi.fn(async () => ok({}));
    vi.stubGlobal("fetch", stub);
    await withMemo(() => get("/sectors/Tech"));
    await withMemo(() => get("/sectors/Tech", { lens: "value" }));
    await withMemo(() => get("/sector"));
    forgetUnder(["/sectors"]);
    await withMemo(() => get("/sector"));
    expect(stub).toHaveBeenCalledTimes(3);
    await withMemo(() => get("/sectors/Tech"));
    await withMemo(() => get("/sectors/Tech", { lens: "value" }));
    expect(stub).toHaveBeenCalledTimes(5);
  });

  it("records how old the server said the figures are", async () => {
    const stub = vi
      .fn()
      .mockResolvedValueOnce({
        ok: true,
        status: 200,
        headers: new Headers({ "X-Data-Stale-Since": "2026-09-27T10:00:00+00:00" }),
        json: async () => ({}),
      } as unknown as Response)
      .mockResolvedValue(ok({}));
    vi.stubGlobal("fetch", stub);
    await get("/x");
    expect(staleSince()).toBe(Date.parse("2026-09-27T10:00:00+00:00"));
    await get("/x");
    expect(staleSince()).toBeNull();
    resetFreshness();
  });

  it("records that the server is refreshing behind its answer", async () => {
    const stub = vi
      .fn()
      .mockResolvedValueOnce({
        ok: true,
        status: 200,
        headers: new Headers({ "X-Data-Refreshing": "1" }),
        json: async () => ({}),
      } as unknown as Response)
      .mockResolvedValue(ok({}));
    vi.stubGlobal("fetch", stub);
    await get("/x");
    expect(isRefreshing("/api/v1/x")).toBe(true);
    expect(staleSince()).toBeNull();
    await get("/x");
    expect(isRefreshing("/api/v1/x")).toBe(false);
    resetFreshness();
  });

  it("a failure is not kept", async () => {
    const stub = vi
      .fn()
      .mockResolvedValueOnce({
        ok: false,
        status: 503,
        statusText: "unavailable",
        headers: new Headers(),
        json: async () => ({ detail: "down", reason: "offline" }),
      } as unknown as Response)
      .mockResolvedValue(ok({ n: 2 }));
    vi.stubGlobal("fetch", stub);
    await expect(withMemo(() => get("/x"))).rejects.toThrow("503");
    expect(await withMemo(() => get("/x"))).toEqual({ n: 2 });
    expect(stub).toHaveBeenCalledTimes(2);
  });
});

describe("timeout", () => {
  afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
  });

  it("gives up on a request the server never answers", async () => {
    vi.useFakeTimers();
    // A fetch that only ever ends by being aborted, as a hung upstream does.
    const stub = vi.fn(
      (_url: string, init: RequestInit) =>
        new Promise<Response>((_, reject) =>
          init.signal?.addEventListener("abort", () =>
            reject(new DOMException("aborted", "AbortError")),
          ),
        ),
    );
    vi.stubGlobal("fetch", stub);
    const answer = get("/ticker/MUA/insiders").catch((error: unknown) => error);
    await vi.advanceTimersByTimeAsync(TIMEOUT_MS + 10);
    const error = await answer;
    expect(error).toBeInstanceOf(ApiError);
    expect(error).toMatchObject({ reason: "timeout" });
    expect(isTransient(error)).toBe(true);
  });

  it("does not report as hung a call the page left view during", async () => {
    // Prod 2026-12-11: an iPhone locked with Home loading; on unlock eight
    // calls reported `timeout` at ~3,036,900 ms each, all answered again at once.
    vi.useFakeTimers();
    const page = Object.assign(new EventTarget(), { visibilityState: "visible" });
    const show = (state: "visible" | "hidden") => {
      page.visibilityState = state;
      page.dispatchEvent(new Event("visibilitychange"));
    };
    vi.stubGlobal("document", page);
    vi.stubGlobal(
      "fetch",
      vi.fn(
        (_url: string, init: RequestInit) =>
          new Promise<Response>((_, reject) =>
            init.signal?.addEventListener("abort", () =>
              reject(new DOMException("aborted", "AbortError")),
            ),
          ),
      ),
    );
    const notes: Note[] = [];
    onRequestNote((note) => notes.push(note));
    try {
      const away = get("/home/closes").catch((error: unknown) => error);
      show("hidden");
      await vi.advanceTimersByTimeAsync(TIMEOUT_MS + 10);
      show("visible");
      expect(await away).toMatchObject({ reason: "timeout" });
      expect(notes).toEqual([]);

      // The same hang with the page in view is still worth a report.
      const seen = get("/portfolio/summary").catch((error: unknown) => error);
      await vi.advanceTimersByTimeAsync(TIMEOUT_MS + 10);
      expect(await seen).toMatchObject({ reason: "timeout" });
      expect(notes.map((n) => n.outcome)).toEqual(["timeout"]);
    } finally {
      onRequestNote(undefined);
      invalidate();
    }
  });
});

describe("abandoned requests", () => {
  afterEach(() => {
    invalidate();
    vi.useRealTimers();
    vi.unstubAllGlobals();
  });

  // A fetch that only ends by being aborted, recording that it was.
  function hanging() {
    const aborted: string[] = [];
    const stub = vi.fn(
      (url: string, init: RequestInit) =>
        new Promise<Response>((_, reject) =>
          init.signal?.addEventListener("abort", () => {
            aborted.push(url);
            reject(new DOMException("aborted", "AbortError"));
          }),
        ),
    );
    vi.stubGlobal("fetch", stub);
    return { stub, aborted };
  }

  it("cancels a request once its only caller has left", async () => {
    vi.useFakeTimers();
    const { aborted } = hanging();
    const scope = new AbortController();
    const answer = scoped(scope.signal, () => get("/x")).catch((e: unknown) => e);
    scope.abort();
    await vi.advanceTimersByTimeAsync(1);
    expect(aborted).toEqual(["/api/v1/x"]);
    expect(await answer).toBeInstanceOf(Cancelled);
    expect(isTransient(await answer)).toBe(false);
  });

  it("keeps a shared request for the caller still waiting", async () => {
    vi.useFakeTimers();
    const { stub, aborted } = hanging();
    const one = new AbortController();
    const two = new AbortController();
    void withMemo(() => get("/x"), one.signal).catch(() => undefined);
    void withMemo(() => get("/x"), two.signal).catch(() => undefined);
    expect(stub).toHaveBeenCalledTimes(1);
    one.abort();
    await vi.advanceTimersByTimeAsync(1);
    expect(aborted).toEqual([]);
    two.abort();
    await vi.advanceTimersByTimeAsync(1);
    expect(aborted).toHaveLength(1);
  });

  it("survives a remount that rejoins before the tick", async () => {
    vi.useFakeTimers();
    const { stub, aborted } = hanging();
    const first = new AbortController();
    void withMemo(() => get("/x"), first.signal).catch(() => undefined);
    first.abort();
    void withMemo(() => get("/x"), new AbortController().signal);
    await vi.advanceTimersByTimeAsync(1);
    expect(stub).toHaveBeenCalledTimes(1);
    expect(aborted).toEqual([]);
  });

  it("never cancels a request somebody asked for unscoped", async () => {
    vi.useFakeTimers();
    const { aborted } = hanging();
    const scope = new AbortController();
    void withMemo(() => get("/x"), scope.signal).catch(() => undefined);
    void withMemo(() => get("/x")).catch(() => undefined);
    scope.abort();
    await vi.advanceTimersByTimeAsync(1);
    expect(aborted).toEqual([]);
  });

  it("a cancelled request is not kept in the memo", async () => {
    vi.useFakeTimers();
    hanging();
    const scope = new AbortController();
    const answer = withMemo(() => get("/x"), scope.signal).catch(() => undefined);
    scope.abort();
    await vi.advanceTimersByTimeAsync(1);
    await answer;
    const stub = vi.fn(async () => ok({ n: 1 }));
    vi.stubGlobal("fetch", stub);
    expect(await withMemo(() => get("/x"))).toEqual({ n: 1 });
    expect(stub).toHaveBeenCalledTimes(1);
  });
});

describe("writesBook", () => {
  it("names every write that changes the book", () => {
    for (const path of [
      "/portfolio/changes",
      "/portfolio/changes/42",
      "/portfolio/transactions",
      "/portfolio/demo",
      "/import/commit",
      "/import/last",
      "/import/fix",
      "/import/ticker",
      "/import/venue",
      "/import/moves/apply",
      "/import/splits/apply",
      "/import/held/apply",
      "/ticker/AAPL/splits",
      "/bank/session",
      "/bank/connections/abc/refresh",
      "/chat/attachments/commit",
      "/chat/proposals/p1/undo?lang=es",
    ])
      expect(writesBook(path), path).toBe(true);
  });

  it("leaves out previews, plans and the writes a screen makes while loading", () => {
    for (const path of [
      "/portfolio/changes/plan",
      "/portfolio/positions/AAPL/removal",
      "/import/preview",
      "/import/venues",
      "/import/record",
      "/import/reupload/dismiss",
      "/bank/auth",
      "/daily",
      "/today",
      "/home/refresh",
      "/prefs",
    ])
      expect(writesBook(path), path).toBe(false);
  });
});

describe("send to the book", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("asks every screen on show again once the write lands", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => ok({})),
    );
    const screen = vi.fn(() => Promise.resolve());
    const off = onReloadAll(screen);
    await send<void>("POST", "/portfolio/changes", { ops: [] });
    expect(screen).toHaveBeenCalledTimes(1);
    await send<void>("POST", "/portfolio/changes/plan", { ops: [] });
    await send("PATCH", "/prefs", {}, { touches: ["/prefs"] });
    expect(screen).toHaveBeenCalledTimes(1);
    off();
  });

  it("asks nobody again when the write is refused", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => ({
        ok: false,
        status: 409,
        headers: new Headers(),
        json: async () => ({}),
      })),
    );
    const screen = vi.fn(() => Promise.resolve());
    const off = onReloadAll(screen);
    await expect(send<void>("POST", "/import/commit", {})).rejects.toBeTruthy();
    expect(screen).not.toHaveBeenCalled();
    off();
  });
});

describe("send types (API-08)", () => {
  // Checked by `tsc`, never called: a known write takes the body its route
  // declares and answers its model.
  it("types a write the schema knows", () => {
    const typed = () =>
      send("POST", "/push/test", { endpoint: "https://push.example" });
    expectTypeOf(typed).returns.resolves.toEqualTypeOf<void>();
    const answered = () => send("PUT", "/plan", {});
    expectTypeOf(answered).returns.resolves.toEqualTypeOf<InvestorPlan>();
    // @ts-expect-error: the route reads `endpoint`, not `url`
    const wrongBody = () => send("POST", "/push/test", { url: "x" });
    // @ts-expect-error: the route has no PATCH
    const wrongVerb = () => send("PATCH", "/push/test", { endpoint: "x" });
    // @ts-expect-error: the route needs a body
    const noBody = () => send("POST", "/push/test");
    expect([wrongBody, wrongVerb, noBody]).toHaveLength(3);
  });
});
