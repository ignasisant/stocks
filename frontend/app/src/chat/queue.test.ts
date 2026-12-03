/**
 * A question queued behind an answer goes once, into the thread it was asked
 * in, and never into another.
 */

import { describe, expect, it } from "vitest";

import { queueStep } from "./queue";

const at = (over: Partial<Parameters<typeof queueStep>[0]>) =>
  queueStep({
    from: "t1",
    thread: "t1",
    busy: false,
    waiting: false,
    live: false,
    ...over,
  });

describe("queueStep", () => {
  it("holds while the answer is being written", () => {
    expect(at({ busy: true })).toBe("hold");
  });

  it("holds while a picture or a voice note is still being read", () => {
    expect(at({ waiting: true })).toBe("hold");
    expect(at({ live: true })).toBe("hold");
  });

  it("sends once the answer is in, in the same thread", () => {
    expect(at({})).toBe("send");
  });

  it("drops it when the reader opened another thread", () => {
    // Leaving mid-answer ends `busy` in the same render: still a drop.
    expect(at({ thread: "t2", busy: false })).toBe("drop");
    expect(at({ thread: "t2", busy: true })).toBe("drop");
    expect(at({ thread: null })).toBe("drop");
  });

  it("follows a first question into the thread its answer files", () => {
    expect(at({ from: null, thread: null, busy: true })).toBe("hold");
    expect(at({ from: null, thread: "t9" })).toBe("send");
    expect(at({ from: undefined, thread: undefined })).toBe("send");
  });
});
