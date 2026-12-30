/**
 * The thread list, which replaces the conversation rather than hovering over
 * it.
 *
 * A search field and date groups need width, and at the drawer's 380px a
 * popover could show a title and nothing that helps choose between two of
 * them. Same reason rename and delete take over the row they belong to: a
 * dialog over a list of threads hides the very titles the reader is deciding
 * between.
 *
 * The daily summaries sit apart, in its own block on top
 * (`Scheduled.tsx`): a briefing every weekday would otherwise bury the
 * conversations the reader started under the ones the app did.
 */

import { Fragment, useState } from "react";
import { dropDraft, readDraft, writeDraft } from "../shell/draft";
import { useLang, useT } from "../shell/i18n";
import { Skeleton } from "../shell/Layout";
import { filed, group, stamp } from "./format";
import { Glyph } from "../ui/Glyph";
import { Markdown } from "./markdown";
import { Scheduled } from "./Scheduled";
import { inView } from "./inView";
import { SubHead } from "./SubHead";
import type { Conversation } from "./types";

/** A thread's display name: its title, or a placeholder while unnamed.
 *  `limit` cuts it only inside running copy (the delete question); the row's
 *  title is left whole so CSS ellipses it at the width the drawer actually has. */
function label(
  conv: Conversation,
  t: (key: string) => string,
  limit = Infinity,
): string {
  const title = (conv.title || "").trim() || t("chat.untitled");
  return title.length <= limit ? title : `${title.slice(0, limit - 1)}…`;
}

function Row({
  conv,
  unread,
  onOpen,
  onRename,
  onDelete,
}: {
  conv: Conversation;
  /** An answer landed on it while the reader was on another (`landed.ts`). */
  unread: boolean;
  onOpen: () => void;
  onRename: (title: string) => void;
  onDelete: () => void;
}) {
  const t = useT();
  const lang = useLang();
  // A rename typed but not saved survives a reload: reopen it where it was left.
  const key = `thread-rename:${conv.id}`;
  const [seed] = useState(() => readDraft<string>(key));
  const [mode, setMode] = useState<"rest" | "rename" | "delete">(() =>
    seed === null ? "rest" : "rename",
  );
  const [draft, setDraft] = useState(seed ?? conv.title);

  if (mode === "rename") {
    return (
      <form
        className="ag-chat-card ag-chat-editing"
        onSubmit={(event) => {
          event.preventDefault();
          dropDraft(key);
          onRename(draft.trim());
          setMode("rest");
        }}
      >
        <input
          className="ag-chat-input"
          value={draft}
          maxLength={80}
          aria-label={t("chat.rename")}
          autoFocus
          onChange={(event) => {
            setDraft(event.target.value);
            writeDraft(key, event.target.value);
          }}
        />
        <div className="ag-chat-confirm-row">
          <button type="submit" className="ag-chat-btn ag-chat-btn-on">
            {t("chat.rename_save")}
          </button>
          <button
            type="button"
            className="ag-chat-btn"
            onClick={() => {
              dropDraft(key);
              setDraft(conv.title);
              setMode("rest");
            }}
          >
            {t("chat.cancel")}
          </button>
        </div>
      </form>
    );
  }

  if (mode === "delete") {
    // Deleting a thread drops its turns and its memory index with it, so the
    // count is named: "9 messages" is the fact that decides it.
    return (
      <div className="ag-chat-card ag-chat-editing" ref={inView}>
        <div className="ag-chat-confirm">
          <Markdown
            text={t(
              conv.messages === 1 ? "chat.delete_confirm_one" : "chat.delete_confirm",
              {
                title: label(conv, t, 24),
                n: conv.messages,
              },
            )}
          />
        </div>
        <div className="ag-chat-confirm-row">
          <button
            type="button"
            className="ag-chat-btn ag-chat-btn-bad"
            onClick={() => {
              setMode("rest");
              onDelete();
            }}
          >
            {t("chat.delete_yes")}
          </button>
          <button type="button" className="ag-chat-btn" onClick={() => setMode("rest")}>
            {t("chat.cancel")}
          </button>
        </div>
      </div>
    );
  }

  // Still being answered, or answered while the reader was elsewhere: said in
  // words on the meta line, with a dot beside the title for the scan down the
  // list. The open thread is neither — its answer is on screen.
  const answering = !conv.active && !!conv.answering;
  const status = answering
    ? t("chat.thread_answering")
    : conv.unanswered
      ? t("chat.thread_unanswered")
      : unread
        ? t("chat.thread_unread")
        : null;
  return (
    <div className={`ag-chat-card${conv.active ? " ag-chat-card-on" : ""}`}>
      <button
        type="button"
        className="ag-chat-card-open"
        title={(conv.title || "").trim() || undefined}
        onClick={onOpen}
      >
        <span className="ag-chat-card-title">
          {status && (
            <span
              className="ag-chat-dot"
              data-state={answering ? "answering" : "unread"}
              aria-hidden="true"
            />
          )}
          {label(conv, t)}
        </span>
        <span className="ag-chat-card-meta">
          {status ? (
            <span className={answering ? undefined : "ag-chat-card-new"}>
              {status} ·{" "}
            </span>
          ) : null}
          {t(conv.messages === 1 ? "chat.thread_meta_one" : "chat.thread_meta", {
            // A run is found by when it went out, not by when it was last read.
            when:
              conv.scheduled || conv.daily
                ? filed(conv.created, lang)
                : stamp(conv.updated, lang),
            n: conv.messages,
          })}
        </span>
      </button>
      <button
        type="button"
        className="ag-chat-icon"
        title={t("chat.rename")}
        aria-label={t("chat.rename")}
        onClick={() => setMode("rename")}
      >
        <Glyph name="edit" size={15} />
      </button>
      <button
        type="button"
        className="ag-chat-icon"
        title={t("chat.delete_thread")}
        aria-label={t("chat.delete_thread")}
        onClick={() => setMode("delete")}
      >
        <Glyph name="trash" size={15} />
      </button>
    </div>
  );
}

export function Threads({
  threads,
  failed,
  unread,
  onBack,
  onOpen,
  onRename,
  onDelete,
  scheduledOpen,
}: {
  /** Null until the listing answers. */
  threads: Conversation[] | null;
  /** The listing did not come: the drawer says so, and nothing is on its way. */
  failed?: boolean;
  unread: ReadonlySet<string>;
  /** Arrived by `?chat=scheduled`: the scheduled block starts unfolded. */
  scheduledOpen?: boolean;
  onBack: () => void;
  onOpen: (cid: string) => void;
  onRename: (cid: string, title: string) => void;
  onDelete: (cid: string) => void;
}) {
  const t = useT();
  const lang = useLang();
  const [needle, setNeedle] = useState("");

  // Client-side filtering: these are tens of threads and their titles are
  // already in memory from the listing above — an index would cost more than
  // it saves.
  // A thread nobody wrote in is no conversation to go back to — the blank one
  // on screen included: its place is the header. Unless its first question is
  // being answered, which is not on disk until the answer lands.
  const said = (threads ?? []).filter(
    (c) => c.messages > 0 || c.answering || c.unanswered,
  );
  const query = needle.trim().toLowerCase();
  const shown = query
    ? said.filter((c) => (c.title || "").toLowerCase().includes(query))
    : said;
  // Every summary in one place, sent as a notification or only read on Today.
  const runs = shown.filter((c) => c.scheduled || c.daily);
  const rest = shown.filter((c) => !c.scheduled && !c.daily);
  const row = (conv: Conversation) => (
    <Row
      conv={conv}
      unread={unread.has(conv.id)}
      onOpen={() => onOpen(conv.id)}
      onRename={(title) => onRename(conv.id, title)}
      onDelete={() => onDelete(conv.id)}
    />
  );

  // The listing comes newest first, so a date group is a run of neighbours.
  const groups: { name: string; rows: Conversation[] }[] = [];
  for (const conv of rest) {
    const name = group(conv.updated, t, lang);
    const last = groups[groups.length - 1];
    if (last && last.name === name) last.rows.push(conv);
    else groups.push({ name, rows: [conv] });
  }
  return (
    <div className="ag-chat-view">
      <SubHead
        title={t("chat.threads_title")}
        back={t("chat.back_thread")}
        onBack={onBack}
      />
      <div className="ag-chat-search">
        <Glyph name="search" size={15} />
        <input
          className="ag-chat-input"
          value={needle}
          placeholder={t("chat.threads_search")}
          aria-label={t("chat.threads_search")}
          autoComplete="off"
          spellCheck={false}
          onChange={(event) => setNeedle(event.target.value)}
        />
      </div>
      <Scheduled
        runs={runs}
        searching={!!query}
        forceOpen={scheduledOpen}
        renderRun={row}
      />
      {groups.map(({ name, rows }) => (
        <section key={name || rows[0]?.id}>
          {name && <div className="ag-chat-group">{name}</div>}
          <div className="ag-chat-rows-card">
            {rows.map((conv) => (
              <Fragment key={conv.id}>{row(conv)}</Fragment>
            ))}
          </div>
        </section>
      ))}
      {/* Two different nothings: an account that has never opened a thread,
          and a search that ruled every thread out. */}
      {!threads && !failed && <Skeleton rows={4} />}
      {threads && !rest.length && !runs.length && (
        <p className="ag-chat-note">
          {t(query ? "chat.threads_no_match" : "chat.threads_empty")}
        </p>
      )}
    </div>
  );
}
