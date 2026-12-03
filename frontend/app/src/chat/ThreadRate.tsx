/**
 * "How's this conversation going?" — bad, fine or good, above the field once
 * a thread has run a few turns (`threadRate.due` says when). One press is the
 * whole answer: the verdict lands on the thread, a short thanks takes its
 * place, and the thread is not asked again. The close button is an answer
 * too ("dismissed"), kept on the thread, so closing it is not undone by a
 * reload.
 *
 * It sits in the composer, under the conversation, and never takes focus: a
 * reader typing the next question types past it.
 */

import { useEffect, useState } from "react";
import { useLang, useT } from "../shell/i18n";
import { Glyph } from "../ui/Glyph";
import { rateThread } from "./api";
import { type Score, due, lastAsked, markAsked } from "./threadAsk";
import type { Conversation } from "./types";

const SHOW_AFTER_MS = 1_200;
const THANKS_MS = 4_000;
// Worst to best, left to right.
const SCORES: { score: Score; key: string }[] = [
  { score: "bad", key: "chat.thread_rate_bad" },
  { score: "fine", key: "chat.thread_rate_fine" },
  { score: "good", key: "chat.thread_rate_good" },
];

// Threads answered in this load: the list that carries `rated` is re-read on
// its own schedule, and switching back before then must not ask again.
const answered = new Set<string>();

export function ThreadRate({
  thread,
  asked,
  finished,
  idle,
}: {
  thread: Conversation | undefined;
  asked: number;
  finished: boolean;
  idle: boolean;
}) {
  const t = useT();
  const lang = useLang();
  const [shown, setShown] = useState<string | null>(null);
  const [thanks, setThanks] = useState(false);
  const [failed, setFailed] = useState(false);
  const [sending, setSending] = useState(false);

  const cid = thread?.id ?? "";
  const ready =
    !!cid &&
    !answered.has(cid) &&
    due({
      thread,
      asked,
      answered: finished,
      idle,
      last: lastAsked(),
      now: Date.now(),
    });

  // A beat after the answer lands, so the ask does not flash in while the
  // last lines settle; gone at once when the reader sends again.
  useEffect(() => {
    if (!ready) {
      setShown(null);
      return;
    }
    const timer = window.setTimeout(() => {
      markAsked(cid);
      setShown(cid);
    }, SHOW_AFTER_MS);
    return () => window.clearTimeout(timer);
  }, [ready, cid]);

  useEffect(() => {
    if (!thanks) return;
    const timer = window.setTimeout(() => setThanks(false), THANKS_MS);
    return () => window.clearTimeout(timer);
  }, [thanks]);

  useEffect(() => {
    setThanks(false);
    setFailed(false);
  }, [cid]);

  const answer = async (score: Score | "dismissed") => {
    if (!shown) return;
    const on = shown;
    setSending(true);
    setFailed(false);
    try {
      await rateThread(on, { score, lang });
      answered.add(on);
      setShown(null);
      setThanks(score !== "dismissed");
    } catch {
      setFailed(true);
    } finally {
      setSending(false);
    }
  };

  if (thanks) {
    return (
      <p className="ag-chat-note ag-chat-rate-thread-done" role="status">
        {t("chat.thread_rate_thanks")}
      </p>
    );
  }
  if (!shown || shown !== cid) return null;

  return (
    <div
      className="ag-chat-rate-thread"
      role="group"
      aria-labelledby="ag-thread-rate-q"
    >
      <span id="ag-thread-rate-q" className="ag-chat-rate-thread-q">
        {failed ? t("chat.api_error") : t("chat.thread_rate_ask")}
      </span>
      <div className="ag-chat-rate-thread-acts">
        {SCORES.map(({ score, key }) => (
          <button
            key={score}
            type="button"
            className="ag-chat-btn"
            disabled={sending}
            onClick={() => void answer(score)}
          >
            {t(key)}
          </button>
        ))}
      </div>
      <button
        type="button"
        className="ag-chat-meta-btn ag-chat-rate-thread-x"
        disabled={sending}
        title={t("chat.close")}
        aria-label={t("chat.close")}
        onClick={() => void answer("dismissed")}
      >
        <Glyph name="close" size={14} />
      </button>
    </div>
  );
}
