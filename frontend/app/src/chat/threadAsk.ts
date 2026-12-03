/**
 * When the chat asks how a whole conversation went (`ThreadRate.tsx`).
 *
 * Thumbs on an answer are there for whoever looks for them, and almost nobody
 * does: in a month every thumbs-down came from the operator's own accounts.
 * So a thread that has run a few turns asks once, above the field, the way
 * Claude's own apps do — good, fine or bad, or close it.
 *
 * Once per thread, and one thread a day on this device: a reader who chats
 * every day is asked about one conversation, not each. The thread that was
 * asked keeps asking until it is answered or closed, so an ask the reader
 * typed past is still there after the next answer, not lost.
 */

import type { Conversation } from "./types";

/** Questions the reader has asked on the thread before it asks back. */
export const MIN_TURNS = 3;
/** One thread asked per this long, per device. */
export const GAP_MS = 24 * 60 * 60 * 1000;

const LAST = "ts.thread_rate_last";

export type Score = "good" | "fine" | "bad";

type Asked = { cid: string; at: number };

export function lastAsked(): Asked | null {
  try {
    const raw = JSON.parse(window.localStorage.getItem(LAST) ?? "null") as unknown;
    if (
      raw &&
      typeof raw === "object" &&
      typeof (raw as Asked).cid === "string" &&
      typeof (raw as Asked).at === "number"
    ) {
      return raw as Asked;
    }
  } catch {
    /* private window or a mangled value: as if never asked */
  }
  return null;
}

export function markAsked(cid: string, now: number = Date.now()): void {
  try {
    window.localStorage.setItem(LAST, JSON.stringify({ cid, at: now }));
  } catch {
    /* private window: the gap is kept for this load only, by the panel */
  }
}

/**
 * Whether the thread on screen should ask now: it is listed, never rated nor
 * closed, has run `MIN_TURNS` questions with the last answer finished, nothing
 * is being written, and either it is the thread already asked or the device
 * has not asked about another one within `GAP_MS`.
 */
export function due({
  thread,
  asked,
  answered,
  idle,
  last,
  now,
}: {
  thread: Conversation | undefined;
  /** Questions on the thread. */
  asked: number;
  /** The last turn is a finished answer the model wrote. */
  answered: boolean;
  /** No answer being written and no statement being read. */
  idle: boolean;
  last: Asked | null;
  now: number;
}): boolean {
  if (!thread || thread.rated || !idle || !answered || asked < MIN_TURNS) return false;
  if (!last || last.cid === thread.id) return true;
  return now - last.at >= GAP_MS;
}
