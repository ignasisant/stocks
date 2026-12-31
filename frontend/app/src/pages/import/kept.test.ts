import { beforeEach, describe, expect, it } from "vitest";
import type { Outcome, Preview, Staged } from "./api";
import {
  forget,
  keep,
  keepReview,
  preview,
  reanswered,
  restored,
  reviewOf,
} from "./kept";
import { opened } from "./doubts";
import { NO_WIPE } from "./Wipe";

const statement = (filename: string): Staged => ({ filename, content: "", bytes: 1 });
const answer = { ok: true, value: {} } as Outcome<Preview>;

function counted() {
  let asked = 0;
  const ask = () => {
    asked += 1;
    return Promise.resolve(answer);
  };
  return { ask, asked: () => asked };
}

describe("the kept statement", () => {
  beforeEach(() => keep(null, NO_WIPE, ""));

  it("is read back as it was left", () => {
    const staged = statement("a.pdf");
    keep(staged, NO_WIPE, "revolut");
    expect(restored()?.staged).toBe(staged);
    expect(restored()?.platform).toBe("revolut");
    keep(null, NO_WIPE, "revolut");
    expect(restored()).toBeNull();
  });

  it("asks the model once per statement, platform and wipe", async () => {
    const staged = statement("a.pdf");
    keep(staged, NO_WIPE, "revolut");
    const { ask, asked } = counted();
    await preview("revolut", staged, false, ask);
    await preview("revolut", staged, false, ask);
    expect(asked()).toBe(1);
    await preview("revolut", staged, true, ask);
    await preview("trading212", staged, true, ask);
    expect(asked()).toBe(3);
  });

  it("asks again to read it as new, and comes back to what an answer gave", async () => {
    const staged = statement("a.csv");
    keep(staged, NO_WIPE, "");
    const { ask, asked } = counted();
    await preview("", staged, false, ask);
    await preview("", staged, false, ask, true);
    expect(asked()).toBe(2);
    const next = { ok: true, value: { digest: "n" } } as Outcome<Preview>;
    reanswered(next);
    expect(await preview("", staged, false, ask, true)).toBe(next);
    expect(asked()).toBe(2);
  });

  it("asks again after a write, and for another statement", async () => {
    const staged = statement("a.pdf");
    keep(staged, NO_WIPE, "revolut");
    const { ask, asked } = counted();
    await preview("revolut", staged, false, ask);
    forget();
    await preview("revolut", staged, false, ask);
    expect(asked()).toBe(2);
    const other = statement("b.pdf");
    keep(other, NO_WIPE, "revolut");
    await preview("revolut", other, false, ask);
    expect(asked()).toBe(3);
  });

  it("does not keep a failure", async () => {
    const staged = statement("a.pdf");
    keep(staged, NO_WIPE, "revolut");
    await expect(
      preview("revolut", staged, false, () => Promise.reject(new Error("down"))),
    ).rejects.toThrow("down");
    const { ask, asked } = counted();
    await preview("revolut", staged, false, ask);
    expect(asked()).toBe(1);
  });

  it("keeps a half-answered review for the reading it was made on", () => {
    const of = {} as Preview;
    const state = { ...opened(of), broker: "ing" };
    keepReview("d:llm", of, state, 3);
    expect(reviewOf("d:llm", of)).toBeNull();
    keep(statement("a.pdf"), NO_WIPE, "auto");
    keepReview("d:llm", of, state, 3);
    expect(reviewOf("d:llm", of)).toMatchObject({ state, total: 3 });
    expect(reviewOf("d:revolut", of)).toBeNull();
    // The same file asked again is another preview, and another review.
    expect(reviewOf("d:llm", {} as Preview)).toBeNull();
    // A write moved the book the lot was checked against.
    forget();
    expect(reviewOf("d:llm", of)).toBeNull();
  });

  it("shares an answer still on its way", async () => {
    const staged = statement("a.pdf");
    keep(staged, NO_WIPE, "revolut");
    const { ask, asked } = counted();
    const first = preview("revolut", staged, false, ask);
    const second = preview("revolut", staged, false, ask);
    expect(second).toBe(first);
    expect(asked()).toBe(1);
  });
});
