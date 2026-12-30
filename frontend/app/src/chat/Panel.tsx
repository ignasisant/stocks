/**
 * The panel's body: two header rows, and whichever view the drawer is on.
 *
 * The rows cost about 70px between them and answer two questions without
 * opening anything — which thread is this, and what is answering it, on how
 * much allowance left.
 *
 * This module is everything the drawer needs *after* it is opened, and it is
 * imported that way: the launcher and the state that outlives a close are in
 * `Drawer.tsx`, which every page pays for, and all of this arrives on the
 * press that needs it. The conversation is not in here either way — it is in
 * `useChat`, above the lazy boundary, so closing the drawer never cancels an
 * answer that is still being written.
 */

import { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";
import type {
  KeyboardEvent as ReactKeyboardEvent,
  PointerEvent as ReactPointerEvent,
} from "react";
import { useStickToBottom } from "use-stick-to-bottom";
import { useT } from "../shell/i18n";
import { useWidth } from "../shell/useWidth";
import { pageFor } from "../shell/pages";
import { useRoute } from "../shell/router";
import { holdScroll } from "../shell/settle";
import { reportProblem } from "../shell/report";
import { Skeleton } from "../shell/Layout";
import { Moves } from "../pages/import/Moves";
import "../pages/import/import.css";
import { Attachment } from "./Attachment";
import { ImportReceipt } from "./Receipt";
import { usePhone } from "../shell/phone";
import { Composer } from "./Composer";
import { isPdf } from "./docs";
import { sorted } from "./pasted";
import { Empty } from "./Empty";
import { Glyph } from "../ui/Glyph";
import { ProviderMark } from "./icons";
import { MemoryView } from "./Memory";
import { PushOffer } from "./PushOffer";
import { Settings } from "./Settings";
import { Setup, needsSetup } from "./Setup";
import { Tabs } from "./Tabs";
import { END_PX, forget, left, note, recall, toldOnly, stayedAtEnd } from "./spot";
import { close as closeTab, fit, readTabs, same, saveTabs } from "./strip";
import { Threads } from "./Threads";
import { ThreadRate } from "./ThreadRate";
import { Status } from "../ui/Status";
import { toast } from "../ui/toast";
import { SharedPanel } from "./SharedPanel";
import { ShareSheet } from "./ShareSheet";
import { rates, Turn } from "./Turn";
import type { ConnectAsk } from "./connect";
import type { Jump } from "./types";
import type { Chat, Statement } from "./useChat";
import {
  applyPixels,
  rememberPixels,
  restoreWidth,
  settle,
  stretchAt,
  WIDE,
  widen,
  widthAt,
} from "./width";

/**
 * The grab strip on the panel's left edge: the one way to size the drawer.
 * No preset buttons in the header: the edge already makes that choice, and
 * the room goes to the thread's name. Pointer events rather than mouse ones, and the pointer is
 * captured on press: the cursor spends the whole drag over the page *behind*
 * the panel, and without capture the first move outside the strip would end
 * it.
 *
 * Keyboard readers get the same range through the arrow keys, because a
 * separator nobody can reach is a control only half the readers have.
 */
function Grip() {
  const t = useT();

  const start = (event: ReactPointerEvent<HTMLDivElement>) => {
    if (event.button !== 0) return;
    const grip = event.currentTarget;
    grip.setPointerCapture(event.pointerId);
    document.body.classList.add("ag-chat-dragging");
    // Where on the strip the finger landed, kept for the whole drag: the edge
    // stays under that same spot instead of jumping to the cursor.
    const edge = grip.parentElement?.getBoundingClientRect().left ?? event.clientX;
    const grab = Math.round(event.clientX - edge);
    const move = (moved: PointerEvent) => applyPixels(stretchAt(moved.clientX - grab));
    const stop = (ended: PointerEvent) => {
      grip.removeEventListener("pointermove", move);
      grip.removeEventListener("pointerup", stop);
      grip.removeEventListener("pointercancel", stop);
      document.body.classList.remove("ag-chat-dragging");
      // A release past a limit springs back to it rather than snapping.
      const x = ended.clientX - grab;
      if (stretchAt(x) !== widthAt(x)) settle();
      rememberPixels(widthAt(x));
    };
    grip.addEventListener("pointermove", move);
    grip.addEventListener("pointerup", stop);
    grip.addEventListener("pointercancel", stop);
    // A drag that starts by selecting the header text behind it reads as a
    // broken handle rather than as a resize.
    event.preventDefault();
  };

  const nudge = (event: ReactKeyboardEvent<HTMLDivElement>) => {
    const step = event.key === "ArrowLeft" ? 24 : event.key === "ArrowRight" ? -24 : 0;
    if (!step) return;
    // The panel's rendered width, not the stored one: the stored one may be a
    // preset, `100vw`, or nothing at all, and all three have to grow by 24px.
    const now = event.currentTarget.parentElement?.getBoundingClientRect().width;
    if (!now) return;
    event.preventDefault();
    rememberPixels(widthAt(window.innerWidth - (now + step)));
  };

  return (
    <div
      className="ag-chat-grip"
      role="separator"
      aria-orientation="vertical"
      aria-label={t("chat.width_drag")}
      title={t("chat.width_drag")}
      // A focusable separator is the ARIA window splitter: it is interactive.
      // oxlint-disable-next-line jsx-a11y/no-noninteractive-tabindex
      tabIndex={0}
      onPointerDown={start}
      onKeyDown={nudge}
    />
  );
}

/**
 * The phone header's ⋮: the list and settings, which the desktop header lays
 * out as icons, in a list that opens under the button. New stays out of it,
 * an icon of its own beside it: the one a reader reaches for most. Pointerdown outside closes it, Esc hands the
 * focus back to the button, and the arrows walk it (`AiAsk`'s menu).
 */
function HeadMenu({
  onThreads,
  onMemory,
  onSettings,
}: {
  onThreads: () => void;
  onMemory: () => void;
  onSettings: () => void;
}) {
  const t = useT();
  const [open, setOpen] = useState(false);
  const box = useRef<HTMLDivElement>(null);
  const toggle = useRef<HTMLButtonElement>(null);
  const items = useRef<(HTMLButtonElement | null)[]>([]);
  useEffect(() => {
    if (!open) return;
    const away = (event: PointerEvent) => {
      if (!box.current?.contains(event.target as Node)) setOpen(false);
    };
    document.addEventListener("pointerdown", away);
    items.current[0]?.focus();
    return () => document.removeEventListener("pointerdown", away);
  }, [open]);
  const walk = (event: ReactKeyboardEvent) => {
    const list = items.current.filter(Boolean) as HTMLButtonElement[];
    const at = list.indexOf(document.activeElement as HTMLButtonElement);
    if (event.key === "Escape" || event.key === "Tab") {
      setOpen(false);
      if (event.key === "Escape") {
        // The drawer's own Esc would close it too: one press, one step back.
        event.stopPropagation();
        event.nativeEvent.stopImmediatePropagation();
        toggle.current?.focus();
      }
      return;
    }
    const next =
      event.key === "ArrowDown"
        ? (at + 1) % list.length
        : event.key === "ArrowUp"
          ? (at - 1 + list.length) % list.length
          : null;
    if (next === null) return;
    event.preventDefault();
    list[next]?.focus();
  };
  const entries: { key: string; glyph: string; run: () => void }[] = [
    { key: "chat.threads_title", glyph: "forum", run: onThreads },
    { key: "chat.menu_memory", glyph: "memory", run: onMemory },
    { key: "chat.settings_short", glyph: "settings", run: onSettings },
  ];
  return (
    <div className="ag-chat-menu" ref={box}>
      <button
        ref={toggle}
        type="button"
        className="ag-chat-icon"
        aria-haspopup="menu"
        aria-expanded={open}
        title={t("chat.menu")}
        aria-label={t("chat.menu")}
        onClick={() => setOpen((was) => !was)}
      >
        <Glyph name="more" size={18} />
      </button>
      {open && (
        <div
          className="ag-chat-menu-list"
          role="menu"
          aria-label={t("chat.menu")}
          onKeyDown={walk}
        >
          {entries.map((entry, n) => (
            <button
              key={entry.key}
              ref={(el) => {
                items.current[n] = el;
              }}
              type="button"
              role="menuitem"
              className="ag-chat-menu-item"
              onClick={() => {
                setOpen(false);
                entry.run();
              }}
            >
              <Glyph name={entry.glyph} size={16} />
              {t(entry.key)}
            </button>
          ))}
        </div>
      )}
    </div>
  );
}

/**
 * "Something wrong?" on an import: the feedback dialog, named as the
 * assistant's import (and the format it was read as), offering the statement
 * when this session still holds it.
 */
function reportImport(statement?: Statement): void {
  const page = statement?.platform
    ? `chat/import?platform=${encodeURIComponent(statement.platform)}`
    : "chat/import";
  reportProblem("bug", {
    page,
    ...(statement ? { file: { name: statement.name, blob: statement.blob } } : {}),
  });
}

export default function Panel({
  chat,
  connect = null,
  onConnectTaken,
  jump = null,
  onJumpTaken,
  thread = null,
  onThreadTaken,
  share = null,
  shareCarryOn = false,
  onShareDone,
  onClose,
  onPark,
}: {
  chat: Chat;
  /** Back from a provider's sign-in: the settings view finishes it. */
  connect?: ConnectAsk | null;
  onConnectTaken?: () => void;
  /** Sent here from a page: the saved memories (`?chat=memory`), the
   *  scheduled runs (`?chat=scheduled`) or the settings (`?chat=settings`). */
  jump?: Jump;
  onJumpTaken?: () => void;
  /** Sent here to one conversation (the daily card's "Ask"). */
  thread?: string | null;
  onThreadTaken?: () => void;
  /** Opened from a shared link (`?share=`): that answer, over the thread. */
  share?: string | null;
  /** Back from a sign-in on it (`&continue=1`): carry on at once. */
  shareCarryOn?: boolean;
  /** The shared answer was left, or carried on from. */
  onShareDone?: () => void;
  onClose: () => void;
  /**
   * Step aside for a page the walkthrough sent the reader to, on a phone —
   * closing, and leaving the parked strip behind (`guide.goto`). Falls back
   * to a plain close where the drawer has no strip to leave.
   */
  onPark?: () => void;
}) {
  const t = useT();
  // A press that writes says so when it could not (`key`), rather than leave
  // the screen as if it had.
  const tried = (work: Promise<unknown>, key = "chat.save_failed") =>
    void work.catch(() => toast.bad(t(key)));
  const [view, setView] = useState<
    "thread" | "threads" | "settings" | "memory" | "shared"
  >(() =>
    // A drawer a page's link opens mounts on that view: mounted on the
    // conversation first, the composer takes the focus and is then removed
    // from under it.
    jump ? (jump === "scheduled" ? "threads" : jump) : share ? "shared" : "thread",
  );
  useEffect(() => {
    if (share) setView("shared");
  }, [share]);
  // The answer whose share sheet is open.
  const [sharing, setSharing] = useState<string | null>(null);
  // Where the memory screen was opened from: its back button returns there.
  const [memoryFrom, setMemoryFrom] = useState<"settings" | "thread">("thread");
  const openMemory = (from: "settings" | "thread") => {
    setMemoryFrom(from);
    setView("memory");
  };
  // The reader left from the key section and comes back to it: the settings
  // view is where the sign-in is finished and where its outcome is said.
  useEffect(() => {
    if (connect) setView("settings");
  }, [connect]);
  const [scheduledOpen, setScheduledOpen] = useState(jump === "scheduled");
  useEffect(() => {
    if (!jump) return;
    if (jump === "scheduled") setScheduledOpen(true);
    setView(jump === "scheduled" ? "threads" : jump);
    onJumpTaken?.();
    // Fires on a new `jump` only: the Drawer's callback is new every render.
    // oxlint-disable-next-line react-hooks/exhaustive-deps
  }, [jump]);
  // An earlier conversation named under an answer, or the one a memory was
  // said in: the thread view, on that thread.
  const openThread = (cid: string) => {
    setView("thread");
    chat.open(cid).then(
      (opened) => {
        // Not in this account's conversations — a notification sent to this
        // device by another account, a thread deleted elsewhere. The reader
        // is back on their own thread and told why nothing opened.
        if (opened === "gone") toast.warn(t("chat.thread_gone"));
        else if (opened === "failed") toast.bad(t("chat.api_error"));
      },
      () => toast.bad(t("chat.api_error")),
    );
  };
  // Not before the drawer's own opening read has landed: it would put the
  // active thread back on top of the one asked for.
  useEffect(() => {
    if (!thread || !chat.ready) return;
    forget(thread);
    openThread(thread);
    onThreadTaken?.();
    // Fires on a new `thread` only: both functions are new every render, and
    // re-running on them would open the thread twice.
    // oxlint-disable-next-line react-hooks/exhaustive-deps
  }, [thread, chat.ready]);
  // Opening the drawer on the guide's own thread is the moment a capability
  // may have been switched on somewhere the guide was not looking — an import
  // in another tab, a key saved in settings. Catch the thread up then, once
  // per open: the walkthrough shows progress rather than a step to re-read.
  const { guideSync, guide, activeId } = chat;
  const synced = useRef(false);
  useEffect(() => {
    if (synced.current || !guide?.active || guide.thread !== activeId) return;
    synced.current = true;
    void guideSync().catch(() => {});
  }, [guide, activeId, guideSync]);

  // A file is being dragged over the conversation. The counter is what makes
  // the overlay survive the pointer crossing a bubble on its way in.
  const [overDrop, setOverDrop] = useState(false);
  // A file dropped on a desktop panel is a file the reader wants to read:
  // its preview opens wide as it lands. Spent once the card has mounted.
  const [dropWide, setDropWide] = useState(false);
  const phone = usePhone();
  useEffect(() => {
    if (chat.preview) setDropWide(false);
  }, [chat.preview]);
  const dragging = useRef(0);
  // The composer's way in for what is dropped up here: a picture waits above
  // its field, so it is the composer that sorts a drop.
  const drops = useRef<((files: File[]) => void) | null>(null);

  // The width lives on the document, which a reload clears; the choice lives
  // in the browser, which one does not. Put the second back on the first as
  // soon as there is a panel to size.
  useEffect(restoreWidth, []);
  // How wide the panel is now, dragged or restored: a wide table's "See wide"
  // is offered only while there is room still to give it.
  const [headRef, panelWidth] = useWidth<HTMLElement>(420);

  // The newest turn stays in view while it writes itself — until the reader
  // scrolls up, and then it stops. That second half is why this is a library
  // and not two lines: `turns` changes on every animation frame of a stream,
  // so pinning the region on each of them means anyone who scrolls back to
  // re-read a figure is dragged to the bottom again a frame later.
  //
  // `initial: "instant"` because opening a thread that already has fifty
  // turns should land at the newest one, not animate down through all of them.
  // Growth while streaming keeps the spring, which is what makes the text
  // read as arriving rather than jumping. Scrolling the region and not the
  // document is still what keeps the page underneath where it was left.
  //
  // A reader who asked for less motion is given none of it: the spring that
  // makes the text read as arriving is exactly the animation the preference
  // is about, and `chat.css` already honours it for the working glyph.
  const calm =
    typeof window !== "undefined" &&
    !!window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
  const { scrollRef, contentRef, isAtBottom, scrollToBottom, stopScroll } =
    useStickToBottom({
      initial: "instant",
      resize: calm ? "instant" : undefined,
    });

  // Where the reader was in this thread (`chat/spot`): noted as they scroll,
  // put back when the thread is drawn again — the drawer reopened after a
  // ticker it sent them to, the thread list and back — unless turns came in
  // since. Laid out before the library's first measure, which would otherwise
  // take the region to the bottom first. Not while a thread is being opened
  // on purpose (`thread`): that is a link to its newest answer.
  const [region, setRegion] = useState<HTMLDivElement | null>(null);
  const placeRegion = useCallback(
    (el: HTMLDivElement | null) => {
      scrollRef(el);
      setRegion(el);
    },
    [scrollRef],
  );
  const turnCount = chat.turns.length;
  const turnsNow = useRef(turnCount);
  turnsNow.current = turnCount;
  const told = useRef(false);
  told.current = toldOnly(chat.turns);
  const drawn = turnCount > 0 && !thread;
  // The thread put back, and with how many turns: one more since is the
  // reader's own question, and that is followed to the bottom again.
  const kept = useRef<{ id: string; turns: number } | null>(null);
  const release = useRef(() => {});
  useLayoutEffect(() => {
    if (!region || !activeId || !drawn) return;
    const top = recall(activeId, turnsNow.current) ?? (told.current ? 0 : null);
    if (top !== null) {
      stopScroll();
      release.current = holdScroll(region, top);
      kept.current = { id: activeId, turns: turnsNow.current };
    }
    const onScroll = () =>
      note(
        activeId,
        region.scrollTop,
        turnsNow.current,
        region.scrollHeight - region.scrollTop - region.clientHeight < END_PX,
      );
    region.addEventListener("scroll", onScroll, { passive: true });
    return () => {
      release.current();
      region.removeEventListener("scroll", onScroll);
      left(activeId);
    };
  }, [region, activeId, drawn, stopScroll]);
  useEffect(() => {
    const was = kept.current;
    if (!was || (was.id === activeId && was.turns === turnCount)) return;
    kept.current = null;
    release.current();
    if (was.id === activeId) void scrollToBottom(calm ? "instant" : undefined);
  }, [activeId, turnCount, scrollToBottom, calm]);

  // The keyboard takes half the region, and the library only watches what is
  // in it: a reader at the end would be left mid-thread, the answer they are
  // replying to under the keys, and no longer followed. And when it closes,
  // as a question is sent, the browser pulls the scroll back to fit, which
  // the library takes for the reader scrolling up and stops following. So
  // whoever was at the end is put back there, once its handling of that
  // scroll (the next frame, plus a timeout of its own) is over. Not for the
  // number pad: it brings its own field into view, which may be higher up.
  useEffect(() => {
    if (!region || !drawn || typeof ResizeObserver === "undefined") return;
    let height = region.clientHeight;
    let frame = 0;
    let timer = 0;
    let owed = false;
    const watch = new ResizeObserver(() => {
      const was = height;
      height = region.clientHeight;
      if (region.closest("[data-pad]")) return;
      owed ||= stayedAtEnd(region, was);
      if (!owed) return;
      cancelAnimationFrame(frame);
      window.clearTimeout(timer);
      frame = requestAnimationFrame(() => {
        timer = window.setTimeout(() => {
          void scrollToBottom("instant");
          // iOS resizes in steps: owed until they stop, or one landing right
          // after this would be measured against a place not yet reached.
          timer = window.setTimeout(() => {
            owed = false;
          }, 500);
        }, 10);
      });
    });
    watch.observe(region);
    return () => {
      watch.disconnect();
      cancelAnimationFrame(frame);
      window.clearTimeout(timer);
    };
  }, [region, drawn, scrollToBottom]);
  // Asking is going to the end, wherever the thread was scrolled to. Only a
  // question of the reader's: an answer that lands leaves them where they are.
  const questions = chat.turns.filter((turn) => turn.role === "user").length;
  const lastSeen = useRef({ id: activeId, questions, turns: turnCount });
  useEffect(() => {
    const was = lastSeen.current;
    lastSeen.current = { id: activeId, questions, turns: turnCount };
    if (chat.busy && was.id === activeId && was.turns > 0 && questions > was.questions)
      void scrollToBottom(calm ? "instant" : undefined);
  }, [activeId, questions, turnCount, chat.busy, scrollToBottom, calm]);

  // The tabs over a wide drawer (`strip.ts`): the thread on screen joins them,
  // and a deleted one leaves, whichever way either happened.
  const [tabs, setTabs] = useState<string[]>(readTabs);
  useEffect(() => {
    setTabs((was) => {
      const next = fit(was, chat.activeId, chat.threads);
      if (same(was, next)) return was;
      saveTabs(next);
      return next;
    });
  }, [chat.activeId, chat.threads]);
  const dropTab = (cid: string) => {
    const next = closeTab(tabs, cid, chat.activeId);
    setTabs(next.tabs);
    saveTabs(next.tabs);
    if (next.open) openThread(next.open);
  };

  const open = chat.threads?.find((c) => c.id === chat.activeId);
  // Some other thread is still being written: the way to the list breathes,
  // as its row does, until the answer lands and the dot turns to "new".
  const elsewhere = !!chat.threads?.some((c) => c.answering && c.id !== chat.activeId);
  // Regenerate, for a finished answer, as an icon in its foot: a refusal
  // carries its own Retry.
  const last = chat.turns[chat.turns.length - 1];
  const regen =
    !chat.busy &&
    !chat.reading &&
    chat.turns.length > 1 &&
    last?.role === "assistant" &&
    !last.error &&
    !last.stopped;
  // The question above the newest answer, refused ones included: it can be
  // asked in other words while nothing is being written under it. Not above
  // an attachment's note, which answers a file and has no question of its own.
  const asked = chat.turns[chat.turns.length - 2];
  const reword =
    !chat.busy &&
    !chat.reading &&
    last?.role === "assistant" &&
    !last.pending &&
    last.action !== "import" &&
    asked?.role === "user" &&
    !!asked.content;
  // Scrolled up from the end: the way back down, and the fade under it.
  const below = !isAtBottom && chat.turns.length > 0;
  const route = useRoute();
  const named = (open?.title || "").trim();
  const state = chat.state;
  // The opening read paints the thread before the state lands (`useChat`):
  // the turns are drawn, the composer waits.
  const early = !state && view === "thread" && chat.turns.length > 0;
  // A file dropped on an empty thread is its first message: the starters make
  // way for the reading line and the card.
  const dropped = chat.reading || chat.preview || chat.imported > 0;
  const provider = state?.providers.find((p) => p.id === state.answering);
  const byok = provider?.needs_key ?? false;
  // Null is not zero: an account the free chain never served has no counter,
  // because "0 of 30 left" would tell it that it spent messages it never sent.
  const quota =
    !byok && state && state.free_left !== null && state.free_cap !== null
      ? state.free_out
        ? t("chat.free_out")
        : t("chat.free_left", { left: state.free_left, cap: state.free_cap })
      : null;

  return (
    <>
      <Grip />
      <header className="ag-chat-head" ref={headRef}>
        <button
          type="button"
          className="ag-chat-thread-btn"
          title={named || t("chat.threads_title")}
          aria-label={
            chat.unread.size > 0
              ? `${t("chat.threads_title")} · ${t("chat.unread_any")}`
              : elsewhere
                ? `${t("chat.threads_title")} · ${t("chat.answering_any")}`
                : t("chat.threads_title")
          }
          onClick={() => setView("threads")}
        >
          <Glyph name="forum" size={16} />
          {/* An answer landed on another thread, or is still being written
              there: the way to the list says so, since the list is where it
              is marked. A phone has no tabs, so this is all it gets. */}
          {(chat.unread.size > 0 || elsewhere) && (
            <span
              className="ag-chat-dot ag-chat-head-dot"
              data-state={chat.unread.size > 0 ? "unread" : "answering"}
              aria-hidden="true"
            />
          )}
          <span className="ag-chat-head-text">
            <span
              className={
                named ? "ag-chat-head-title" : "ag-chat-head-title ag-chat-untitled"
              }
            >
              {named || t("chat.untitled")}
            </span>
            {/* A phone's second line: the status row folded under the title,
                since that row is hidden there to keep the thread's height. */}
            {provider && (
              <span className="ag-chat-head-sub">
                {quota ? `${provider.label} · ${quota}` : provider.label}
              </span>
            )}
          </span>
        </button>
        <button
          type="button"
          className="ag-chat-icon"
          title={t("chat.new")}
          aria-label={t("chat.new")}
          onClick={() => {
            setView("thread");
            tried(chat.create(), "chat.create_failed");
          }}
        >
          <Glyph name="add" size={18} />
        </button>
        <button
          type="button"
          className="ag-chat-icon ag-chat-head-wide ag-chat-head-end"
          title={t("chat.settings_short")}
          aria-label={t("chat.settings_short")}
          aria-pressed={view === "settings" || view === "memory"}
          onClick={() =>
            setView(view === "settings" || view === "memory" ? "thread" : "settings")
          }
        >
          <Glyph name="settings" size={18} />
        </button>
        {/* A phone keeps two controls in the header, at 44px: New above,
            and this menu (the list, settings). Close is desktop-only: there
            the tab bar's other items and the handle's swipe leave. */}
        <HeadMenu
          onThreads={() => setView("threads")}
          onMemory={() => openMemory("thread")}
          onSettings={() => setView("settings")}
        />
        <button
          type="button"
          className="ag-chat-icon ag-chat-head-wide"
          title={t("chat.close")}
          aria-label={t("chat.close")}
          onClick={onClose}
        >
          <Glyph name="close" size={18} />
        </button>
      </header>
      {/* The handle a finger pulls the phone's drawer down by (`Drawer`'s
          swipe); nothing to drag on a desktop, where it is not drawn. */}
      <div className="ag-chat-handle" aria-hidden="true" />

      {chat.threads && (
        <Tabs
          tabs={tabs}
          threads={chat.threads}
          activeId={chat.activeId}
          unread={chat.unread}
          onOpen={openThread}
          onClose={dropTab}
        />
      )}

      {/* Not over the list, settings or memory: they carry a bar of their own,
          and a third would take the room the screen was opened for. */}
      {provider && (view === "thread" || view === "shared") && (
        <div className="ag-chat-status">
          <span
            className="ag-chat-provider"
            title={
              chat.model
                ? t("chat.using", { provider: provider.label, model: chat.model })
                : undefined
            }
          >
            <ProviderMark provider={provider} />
            {provider.label}
          </span>
          {quota && (
            <span className="ag-chat-quota" title={t("chat.free_left_label")}>
              {quota}
            </span>
          )}
          {/* The page the question is asked from: what the assistant is told
              the reader is looking at. */}
          <span className="ag-chat-ctx">
            {t("chat.viewing", { page: t(pageFor(route.page).label) })}
          </span>
        </div>
      )}

      {chat.failed && (
        <div className="ag-chat-note ag-chat-broken" role="alert">
          <p>{t("chat.api_error")}</p>
          <button type="button" className="ag-chat-btn" onClick={chat.reload}>
            {t("common.retry")}
          </button>
        </div>
      )}

      {!state && !early && !chat.failed && view !== "shared" && (
        <div className="ag-chat-body">
          <Skeleton rows={4} />
        </div>
      )}

      {state && view === "threads" && (
        <Threads
          failed={!!chat.failed}
          threads={chat.threads}
          unread={chat.unread}
          scheduledOpen={scheduledOpen}
          onBack={() => setView("thread")}
          onOpen={openThread}
          onRename={(cid, title) => tried(chat.rename(cid, title))}
          onDelete={(cid) => tried(chat.remove(cid), "chat.delete_failed")}
        />
      )}

      {state && view === "settings" && (
        <Settings
          state={state}
          busy={chat.busy}
          thread={
            open ? { id: open.id, title: open.title, messages: open.messages } : null
          }
          onBack={() => setView("thread")}
          onSave={(patch) => tried(chat.settings(patch))}
          onState={chat.apply}
          onDeleteThread={(cid) => tried(chat.remove(cid), "chat.delete_failed")}
          connect={connect}
          onConnectTaken={onConnectTaken}
          onMemory={() => openMemory("settings")}
          onLeave={onPark ?? onClose}
        />
      )}

      {view === "shared" && share && (
        <SharedPanel
          id={share}
          carryOnNow={shareCarryOn}
          onClose={() => {
            setView("thread");
            onShareDone?.();
          }}
          onContinue={(cid) => {
            onShareDone?.();
            openThread(cid);
          }}
          onLeave={onPark ?? onClose}
        />
      )}

      {state && view === "memory" && (
        <MemoryView
          from={memoryFrom}
          on={state.memory ?? true}
          busy={chat.busy}
          onSwitch={(next) => tried(chat.settings({ memory: next }))}
          onBack={() => setView(memoryFrom)}
          onOpen={openThread}
        />
      )}

      {(state || early) && view === "thread" && (
        <>
          {/* Dropping a statement on the conversation is the same import the
              paperclip starts — the drawer simply says so while something is
              being dragged over it. Counted rather than toggled: dragleave
              fires on every child the pointer crosses. */}
          <div
            className="ag-chat-stage"
            onDragEnter={(event) => {
              if (!event.dataTransfer.types.includes("Files")) return;
              event.preventDefault();
              dragging.current += 1;
              setOverDrop(true);
            }}
            onDragOver={(event) => {
              if (event.dataTransfer.types.includes("Files")) event.preventDefault();
            }}
            onDragLeave={() => {
              dragging.current = Math.max(0, dragging.current - 1);
              if (!dragging.current) setOverDrop(false);
            }}
            onDrop={(event) => {
              event.preventDefault();
              dragging.current = 0;
              setOverDrop(false);
              const dropped = Array.from(event.dataTransfer.files ?? []);
              if (!dropped.length) return;
              // Pictures join the question; of the rest, one file: an
              // attachment is a preview somebody confirms, and a second
              // would queue a second card behind the first.
              const { statement } = sorted(dropped, state?.screenshots ?? false);
              // A PDF may be one to ask about, which opens no card: the
              // composer asks which, and nothing goes wide on a guess.
              const reads =
                statement && !isPdf(statement) && !chat.busy && !chat.reading;
              if (reads) setDropWide(true);
              if (drops.current) drops.current(dropped);
              else if (reads) void chat.attach(statement);
            }}
          >
            {overDrop && state && (
              <p className="ag-chat-drop">
                {t(state.screenshots ? "chat.drop_zone_any" : "chat.drop_zone", {
                  mb: state.upload_max_mb,
                })}
              </p>
            )}
            <div
              className={["ag-chat-scroll", below && "ag-chat-scroll-fade"]
                .filter(Boolean)
                .join(" ")}
              ref={placeRegion}
            >
              <div className="ag-chat-stream" ref={contentRef}>
                {chat.turns.length ? (
                  chat.turns.map((turn, i, all) => (
                    <Turn
                      key={i}
                      turn={turn}
                      skills={state?.skills ?? []}
                      providers={state?.providers ?? []}
                      walk={
                        chat.guide
                          ? {
                              state: chat.guide,
                              onNext: chat.guideAdvance,
                              onSkip: () => tried(chat.guideFinish("skipped")),
                              onLeave: onPark ?? onClose,
                            }
                          : null
                      }
                      cap={state?.free_cap ?? null}
                      onRetry={chat.retry}
                      // Only the newest turn can be discarded: an older refusal
                      // is history the reader has already moved past.
                      onDrop={i === chat.turns.length - 1 ? chat.drop : undefined}
                      // Who else could answer this minute: the free chain
                      // while today's allowance lasts, a BYOK provider only
                      // with a key in hand. A pick that still needs one goes
                      // through settings instead.
                      switchTo={state?.providers.filter(
                        (p) =>
                          p.id !== state.answering &&
                          (p.needs_key
                            ? p.has_key
                            : !state.free_out && (state.free_left ?? 0) > 0),
                      )}
                      onSwitch={(provider) => tried(chat.retryWith(provider))}
                      onPickAi={() => setView("settings")}
                      // A table wider than the column it landed in: one press
                      // to the next width that holds it.
                      onWiden={phone || panelWidth >= WIDE ? undefined : widen}
                      onDecide={chat.decide}
                      onUndo={chat.undo}
                      onLeave={onPark ?? onClose}
                      onPress={(activity, action) => chat.press(i, activity, action)}
                      onOpenThread={openThread}
                      onMemory={() => openMemory("thread")}
                      askRating={rates(turn)}
                      // The exchange being asked right now: the question and
                      // the answer under it come in; a thread opened onto
                      // history is already there and does not.
                      fresh={chat.busy && i >= all.length - 2}
                      onRated={(vote) => turn.id && chat.rated(turn.id, vote)}
                      onRegenerate={
                        regen && i === all.length - 1 ? chat.regenerate : undefined
                      }
                      onEdit={reword && i === all.length - 2 ? chat.edit : undefined}
                      onShare={turn.id ? () => setSharing(turn.id ?? null) : undefined}
                      // An import this session read, or the newest one: an
                      // older note from another day is history, and a link
                      // under every one of them would be noise. Once per
                      // import: not on the note the card below already
                      // carries it for, nor on the "read" note an "imported"
                      // one follows.
                      onReport={
                        turn.role !== "user" &&
                        (chat.statementOf(turn) ||
                          (turn.action === "import" && i === all.length - 1)) &&
                        !(chat.preview && i === all.length - 1) &&
                        !(
                          all[i + 1]?.role === "assistant" &&
                          all[i + 1]?.action === "import"
                        )
                          ? () => reportImport(chat.statementOf(turn))
                          : undefined
                      }
                    />
                  ))
                ) : chat.opening || !chat.ready ? (
                  // Not the starters: they are an empty thread's, and this one
                  // is only empty until its turns arrive.
                  <Status label={t("common.loading")} />
                ) : !state || dropped ? null : needsSetup(state) ? (
                  <Setup
                    state={state}
                    onSave={(patch) => tried(chat.settings(patch))}
                    onSettings={() => setView("settings")}
                  />
                ) : (
                  <Empty
                    onAsk={(question) => void chat.send(question)}
                    onLeave={onPark ?? onClose}
                    threads={chat.threads ?? []}
                    activeId={chat.activeId}
                    onOpen={openThread}
                  />
                )}
                {/* Below the turns, not inside one: the note the server filed
                    is the turn, and this card is the offer it refers to —
                    which is why a reload keeps the first and drops the
                    second. */}
                {/* Shares that only changed broker, offered where the import
                    happened. A statement cannot say "these moved": the old
                    broker prints a sale and the new one a balance, and a file
                    imported through the assistant never passes the Import
                    page that has always asked. Only after a batch this drawer
                    wrote — a book nobody touched here is that page's business,
                    and scanning it on every open would cost a request for a
                    question nobody raised. */}
                {chat.imported > 0 && !chat.preview && (
                  <Moves enabled nonce={chat.imported} onApplied={() => {}} />
                )}
                {chat.receipt && !chat.preview && (
                  <ImportReceipt receipt={chat.receipt} />
                )}
                {chat.preview && (
                  <Attachment
                    preview={chat.preview}
                    busy={chat.reading || chat.busy}
                    importing={chat.work?.kind === "importing"}
                    wide={dropWide}
                    onImport={(broker, fresh, dupes) =>
                      void chat.commitImport(broker, fresh, dupes)
                    }
                    onDiscard={chat.discardImport}
                    onRemap={chat.remap}
                    onReport={() => reportImport(chat.staged())}
                  />
                )}
                {/* At the bottom, where the card is about to land — below
                    the one it replaces, if there is one. Reading a statement
                    can take a model call on an unknown format, and the clip
                    going grey is all that would happen otherwise. */}
                {chat.work?.kind === "reading" && (
                  <Status
                    patient
                    label={t("chat.work_reading", { filename: chat.work.filename })}
                  />
                )}
                {/* An answer taking a while is when "tell me when it's ready"
                    means something; the offer waits for that itself. */}
                <PushOffer busy={chat.busy} />
              </div>
            </div>
            {/* Escaping the lock has to be undoable, or the reader who
                scrolled up to check something is left scrolling back down
                through an answer that grew while they read. */}
            {below && (
              <div className="ag-chat-float">
                <button
                  type="button"
                  className="ag-chat-down"
                  title={t("chat.scroll_down")}
                  aria-label={t("chat.scroll_down")}
                  onClick={() => void scrollToBottom(calm ? "instant" : undefined)}
                >
                  <Glyph name="down" size={18} />
                </button>
              </div>
            )}
          </div>
          {state ? (
            <Composer
              state={state}
              busy={chat.busy}
              reading={chat.reading}
              settling={chat.opening || !chat.ready}
              onSend={(text, spoken, deep, shots, docs) =>
                void chat.send(text, spoken, false, deep, undefined, shots, false, docs)
              }
              onStop={chat.stop}
              onSave={(patch) => tried(chat.settings(patch))}
              onAttach={(file) => void chat.attach(file)}
              onSettings={() => setView("settings")}
              drops={drops}
              thread={chat.activeId}
              above={
                <ThreadRate
                  thread={open}
                  asked={chat.turns.filter((turn) => turn.role === "user").length}
                  finished={!!last && rates(last)}
                  idle={!chat.busy && !chat.reading}
                />
              }
            />
          ) : (
            // The field needs the state (lenses, voice, upload types); the
            // turns above do not, so they are drawn while it is still coming.
            <div className="ag-chat-composer">
              <Skeleton rows={1} />
            </div>
          )}
        </>
      )}
      {sharing && (
        <ShareSheet
          tid={sharing}
          links={chat.turns.find((turn) => turn.id === sharing)?.shares ?? []}
          onShared={(links) => chat.shared(sharing, links)}
          onClose={() => setSharing(null)}
        />
      )}
    </>
  );
}
