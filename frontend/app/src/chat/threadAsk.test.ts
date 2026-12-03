/**
 * When a thread asks how it went (`threadAsk.ts`): after a few questions,
 * once per thread, one thread a day per device.
 */

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { GAP_MS, MIN_TURNS, due, lastAsked, markAsked } from "./threadAsk";
import type { Conversation } from "./types";

const NOW = Date.parse("2026-12-03T12:00:00Z");

function conv(id: string, rated = ""): Conversation {
  return {
    id,
    title: `Thread ${id}`,
    title_auto: true,
    created: "2026-12-03T09:00:00Z",
    updated: "2026-12-03T09:00:00Z",
    messages: 6,
    active: true,
    rated,
  };
}

const ready = { asked: MIN_TURNS, answered: true, idle: true, last: null, now: NOW };

describe("asking about a conversation", () => {
  beforeEach(() => {
    const kept = new Map<string, string>();
    vi.stubGlobal("window", {
      localStorage: {
        getItem: (key: string) => kept.get(key) ?? null,
        setItem: (key: string, value: string) => void kept.set(key, value),
      },
    });
  });
  afterEach(() => vi.unstubAllGlobals());

  it("waits for a few questions with the last one answered", () => {
    expect(due({ ...ready, thread: conv("a"), asked: MIN_TURNS - 1 })).toBe(false);
    expect(due({ ...ready, thread: conv("a"), answered: false })).toBe(false);
    expect(due({ ...ready, thread: conv("a") })).toBe(true);
  });

  it("is never there while an answer is being written", () => {
    expect(due({ ...ready, thread: conv("a"), idle: false })).toBe(false);
  });

  it("is asked once: a verdict or a close ends it", () => {
    for (const rated of ["good", "fine", "bad", "dismissed"]) {
      expect(due({ ...ready, thread: conv("a", rated) })).toBe(false);
    }
    expect(due({ ...ready, thread: undefined })).toBe(false);
  });

  it("asks about one thread a day, and keeps asking on that one", () => {
    const last = { cid: "a", at: NOW - 60_000 };
    expect(due({ ...ready, thread: conv("a"), last })).toBe(true);
    expect(due({ ...ready, thread: conv("b"), last })).toBe(false);
    const yesterday = { cid: "a", at: NOW - GAP_MS };
    expect(due({ ...ready, thread: conv("b"), last: yesterday })).toBe(true);
  });

  it("remembers the thread it asked on this device", () => {
    expect(lastAsked()).toBeNull();
    markAsked("c_1", NOW);
    expect(lastAsked()).toEqual({ cid: "c_1", at: NOW });
    window.localStorage.setItem("ts.thread_rate_last", "{oops");
    expect(lastAsked()).toBeNull();
  });
});
