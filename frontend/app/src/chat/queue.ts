/**
 * What becomes of a question queued in the composer, render by render.
 *
 * It waits on an answer being written (`busy`), on a picture or document still
 * being read (`waiting`) or on a voice note (`live`), and goes once none of
 * those is left. Leaving the thread drops it, and that check comes first:
 * opening another thread mid-answer ends `busy` in the same render, and read
 * the other way round that would post the question into the thread opened.
 *
 * `from` is the thread it was queued in. `null` is a first question's thread,
 * which has no id until its answer files one: whatever thread that turns out
 * to be is the one the queued question belongs to.
 */
export function queueStep({
  from,
  thread,
  busy,
  waiting,
  live,
}: {
  from: string | null | undefined;
  thread: string | null | undefined;
  busy: boolean;
  waiting: boolean;
  live: boolean;
}): "drop" | "hold" | "send" {
  if (from != null && thread !== from) return "drop";
  if (busy || waiting || live) return "hold";
  return "send";
}
