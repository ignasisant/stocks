/**
 * The assistant, on every page: a launcher, and the panel it opens.
 *
 * Only this much is paid for by a reader who never opens it — the button, the
 * open flag and the conversation state. Everything the panel draws arrives on
 * the press that needs it, which is the same bargain `shell/pages.ts` makes
 * for a page nobody navigates to.
 *
 * The conversation lives here rather than inside the panel so that closing the
 * drawer is not a cancel: an answer keeps being written, the turn keeps being
 * assembled, and re-opening shows what carried on without anyone watching.
 *
 * Open survives a reload, because a panel that collapsed back to its icon on
 * every navigation would lose a conversation mid-question. The flag is the
 * account's (`chat_panel_open` in prefs), so every device agrees about whether
 * this account keeps the assistant open.
 */

import { wantField } from "./fieldFocus";
import { Suspense, lazy, useCallback, useEffect, useRef, useState } from "react";
import { send } from "../shell/api";
import { useOnScreenBeat } from "../shell/push";
import { appleMobile } from "../shell/install";
import { isStandalone } from "../shell/resume";
import { markOffered, offer, offered, useWaiting } from "../shell/waiting";
import { useT } from "../shell/i18n";
import {
  type Brief,
  roomBeside,
  setAssistantUnread,
  setAssistantWorking,
  useAssistantAsks,
  useAssistantCloses,
  useAssistantAttach,
  useAssistantThreads,
} from "../shell/assistant";
import { useSession } from "../shell/session";
import { Glyph } from "../ui/Glyph";
import { useRoute } from "../shell/router";
import {
  useFieldInView,
  useKeyboardFit,
  usePresence,
  useSwipeDismiss,
} from "../shell/useSheet";
import { isPhone, usePhone } from "../shell/phone";
import { ChatAurora } from "../shell/ambient";
import { autoSeen, markAutoSeen, readGuide, type GuideState } from "./guide";
import { useChat } from "./useChat";
import { toast } from "../ui/toast";
import { hasDraft } from "./draft";
import { restoreWidth } from "./width";
import type { ConnectAsk } from "./connect";
import type { Jump } from "./types";
import "./chat.css";

const Panel = lazy(() => import("./Panel"));

/**
 * The parked walkthrough: one line above the tab bar, on a phone.
 *
 * `guide.render_strip`. On a phone the drawer is the whole viewport, so a
 * "take me there" has to close it to show the page it points at — and closing
 * it without a trace would leave a newcomer on an unfamiliar page with no way
 * back into the tour but finding the launcher and remembering the thread. The
 * strip says where the guide is and holds the two ways on: back into it, or
 * out for good. It takes the launcher's place while it is up, because it *is*
 * the launcher, with the context the round button cannot carry.
 */
function GuideStrip({
  guide,
  onResume,
  onExit,
}: {
  guide: GuideState;
  onResume: () => void;
  onExit: () => void;
}) {
  const t = useT();
  const step = guide.step;
  if (!step) return null;
  return (
    <div className="ag-guide-strip" role="region" aria-label={t("guide.thread_title")}>
      <span className="ag-guide-strip-text">
        {t("guide.strip_progress", {
          n: guide.index,
          total: guide.of,
          title: t(step.title_key),
        })}
      </span>
      <button type="button" className="ag-chat-btn ag-chat-btn-on" onClick={onResume}>
        <Glyph name="forum" size={14} />
        {t("guide.strip_open")}
      </button>
      <button type="button" className="ag-guide-skip" onClick={onExit}>
        {t("guide.strip_exit")}
      </button>
    </div>
  );
}

/** The one toast that says an answer landed elsewhere (`landed.ts`). */
const LANDED_TOAST = "chat-landed";
/** The one that says a notification is still unopened. */
const WAITING_TOAST = "chat-waiting";

/** Where the focus goes when the drawer's state settles: only a change moves
 *  it, so a load that restored the drawer leaves it on the document. */
export function focusMove(was: boolean, open: boolean): "panel" | "fab" | null {
  if (was === open) return null;
  return open ? "panel" : "fab";
}

export function Drawer() {
  const t = useT();
  const { prefs } = useSession();
  // A drawer left open comes back open on a wide screen, beside the page. On
  // a phone it would be the whole screen: whatever brought the reader in —
  // a notification's page, a shared link — would sit hidden under the last
  // conversation, so a phone starts on the page. The explicit ways in below
  // (`?thread=`, `?chat=`, the guide, a draft) still open it.
  const [open, setOpen] = useState(() => !!prefs.chat_panel_open && !isPhone());
  const { page, params, setParams } = useRoute();
  const chat = useChat(open);
  const { aim, hold, leftBehind } = chat;
  // What the reader was notified of and has not opened (`shell/waiting`).
  const waiting = useWaiting(open ? chat.activeId : null);
  // The walkthrough sent the reader to a page and the drawer stepped aside
  // (phones only — see `GuideCard.useVisit`). Per tab and in memory; any open
  // of the drawer clears it.
  const [parked, setParked] = useState(false);

  const show = useCallback((next: boolean) => {
    setOpen(next);
    if (next) setParked(false);
    // Fire and forget: the panel has already moved, and a preference that
    // failed to save is worth exactly one lost reload — not an error in front
    // of someone who was trying to close a drawer.
    void send(
      "PATCH",
      "/prefs",
      { chat_panel_open: next },
      { touches: ["/prefs"] },
    ).catch(() => {});
  }, []);

  // A page asked something (the Ticker header's "Analyse with AI"). Open, then
  // send — but not before the drawer knows which thread it is writing to, or
  // the question would open a second one. Queued rather than sent on the spot
  // for the same reason: the press happens while `useChat` is still loading.
  // `fresh` (Review's "Ask the AI") starts a new conversation first: a prompt
  // that long is its own subject, not a follow-up to whatever was on screen.
  // `brief` is the Ticker page's angle, expanded by the server. `topic` says
  // what it is about: the thread on that subject is picked back up within the
  // hour, or a new one started (`placed` once that is done, `follow`).
  const [queued, setQueued] = useState<{
    text: string;
    fresh: boolean;
    brief?: Brief;
    topic?: string;
    placed?: boolean;
  } | null>(null);
  // A page opened one conversation (the daily card's "Ask"): the panel
  // switches to it once the drawer has finished its own opening read, the way
  // `memory` below hands it a view.
  const [thread, setThread] = useState<string | null>(null);
  // Every thread this visit was sent to, so none of them is offered again.
  const went = useRef(new Set<string>());
  const onThread = useCallback(
    (cid: string) => {
      went.current.add(cid);
      aim();
      setThread(cid);
      show(true);
    },
    [aim, show],
  );
  useAssistantThreads(onThread);
  // Opened by hand with something unread: that is what the reader came for,
  // far more often than a blank page. Unless they bring words of their own.
  const unopened = waiting?.id;
  const openUp = useCallback(() => {
    if (!open && unopened && !hasDraft()) onThread(unopened);
    else show(true);
  }, [open, unopened, onThread, show]);

  const onAsk = useCallback(
    (prompt: string | null, fresh = false, brief?: Brief, topic?: string) => {
      // A null prompt is "show me the assistant" — the tour's stop and the
      // Home checklist's row both mean that, and neither should spend a turn.
      // A question asked on reopening, of a thread left long ago, is a new
      // subject too (`chat/fresh.ts`).
      if (prompt) {
        hold();
        setQueued({
          text: prompt,
          fresh: fresh || (!open && leftBehind()),
          brief,
          topic,
        });
        show(true);
      } else openUp();
    },
    [hold, leftBehind, open, openUp, show],
  );
  useAssistantAsks(onAsk);
  const onClose = useCallback(() => show(false), [show]);
  useAssistantCloses(onClose);

  const { state, ready, busy, opening, reading, send: ask, create, follow } = chat;
  // At it on any thread — the one on screen, or one the reader left to be
  // answered while they moved to another.
  const working = busy || !!chat.threads?.some((c) => c.answering);
  const unread = chat.unread.size > 0 || !!waiting;
  // The remembered width goes on the document with the drawer, not with the
  // panel's first open: whoever asks whether the panel would fit beside the
  // page (`shell/assistant.roomBeside`) asks before it has ever been opened.
  useEffect(restoreWidth, []);
  // The phone tab bar's Assistant item shows both while the drawer is shut.
  useEffect(() => {
    setAssistantWorking(working && !open);
    return () => setAssistantWorking(false);
  }, [working, open]);
  useEffect(() => {
    setAssistantUnread(unread && !open);
    return () => setAssistantUnread(false);
  }, [unread, open]);
  // An answer landed on a thread the reader is not on (`landed.ts`): one
  // toast, replaced by the next landing rather than stacked, and gone once
  // that thread is opened some other way. The thread's dot outlives it.
  const { notice, dismissNotice } = chat;
  // A toast keeps the words it was given: said before the catalog arrives, it
  // stays on screen as bare keys. `t` changes when it does, and runs it again.
  const worded = t.has("chat.landed_open");
  useEffect(() => {
    if (!notice) {
      toast.dismiss(LANDED_TOAST);
      return;
    }
    if (!worded) return;
    const name = (notice.title || "").trim() || t("chat.untitled");
    const title = name.length <= 40 ? name : `${name.slice(0, 39)}…`;
    const say = notice.ok ? toast.ok : toast.warn;
    say(t(notice.ok ? "chat.landed" : "chat.landed_failed", { title }), {
      id: LANDED_TOAST,
      action: {
        label: t("chat.landed_open"),
        onClick: () => {
          dismissNotice();
          onThread(notice.id);
        },
      },
    });
  }, [notice, dismissNotice, onThread, worded, t]);

  // Arrived with something unread and no address to it: a press an iPhone
  // lost on the way opens it, anything else says it is there. Once each.
  const pushed = params.get("thread");
  useEffect(() => {
    if (
      !worded ||
      !waiting ||
      pushed ||
      went.current.has(waiting.id) ||
      offered(waiting)
    )
      return;
    markOffered(waiting);
    const iosApp = isStandalone() && appleMobile();
    if (offer(waiting, Date.now(), { iosApp, open }) === "open") {
      onThread(waiting.id);
      return;
    }
    const say = waiting.failed ? toast.warn : toast.ok;
    say(
      waiting.summary
        ? t("chat.waiting_summary")
        : t(waiting.failed ? "chat.landed_failed" : "chat.landed", {
            title: waiting.title || t("chat.untitled"),
          }),
      {
        id: WAITING_TOAST,
        duration: 15_000,
        action: { label: t("chat.landed_open"), onClick: () => onThread(waiting.id) },
      },
    );
  }, [waiting, pushed, open, onThread, worded, t]);
  useEffect(() => {
    if (!waiting) toast.dismiss(WAITING_TOAST);
  }, [waiting]);
  useEffect(() => {
    // After the opening read: it sets the thread on screen when it lands,
    // and would take the drawer back off the one this question went to.
    if (!queued || !open || !state || !ready) return;
    if (queued.topic && !queued.placed) {
      // Same as `fresh` below, but the thread is the subject's: this one, an
      // earlier one, or a new one. Asked where the reader is if that fails.
      setQueued(null);
      void follow(queued.topic)
        .catch(() => {})
        .finally(() => setQueued({ ...queued, placed: true, fresh: false }));
      return;
    }
    if (queued.fresh) {
      // A new thread leaves any answer still being written to finish on the
      // server, so it need not wait for one. Sent once the new thread is the
      // active one; if it could not be made, asked where the reader already is.
      setQueued(null);
      void create()
        .catch(() => {})
        .finally(() => setQueued({ ...queued, fresh: false }));
      return;
    }
    if (busy || opening || reading) return;
    setQueued(null);
    void ask(
      queued.text,
      false,
      false,
      false,
      queued.brief,
      undefined,
      false,
      undefined,
      queued.topic,
    );
  }, [queued, open, state, ready, busy, opening, reading, ask, create, follow]);

  // A page handed over a statement (Import's "Import with the assistant"):
  // read once the drawer is open and free, as the paperclip would. Queued for
  // the same reason as a question: the press can land while `useChat` loads.
  const [statement, setStatement] = useState<File | null>(null);
  const onStatement = useCallback(
    (file: File) => {
      hold();
      setStatement(file);
      show(true);
    },
    [hold, show],
  );
  useAssistantAttach(onStatement);
  useEffect(() => {
    if (!statement || !open || !state || !ready) return;
    if (busy || opening || reading) return;
    setStatement(null);
    void chat.attach(statement);
  }, [statement, open, state, ready, busy, opening, reading, chat]);

  // The walkthrough opens itself, in the drawer — once per tab, and only for
  // an account the server says is still owed an automatic open (the guide is
  // not finished and fewer than three have been spent). `?guide=1` or
  // `?guide=<step>` opens it on request, which spends nothing, and is read
  // once and taken off the URL so the next navigation does not reopen what
  // was just closed.
  const [guideAsk, setGuideAsk] = useState<{ step?: string; auto: boolean } | null>(
    null,
  );
  const asked = params.get("guide");
  useEffect(() => {
    if (asked) {
      setParams({ guide: undefined });
      const top = ["1", "true", "yes"].includes(asked.toLowerCase());
      setGuideAsk({ auto: false, step: top ? undefined : asked });
      hold();
      show(true);
      return;
    }
    if (autoSeen()) return;
    markAutoSeen();
    readGuide()
      .then((guide) => {
        if (guide.surface !== "chat" || !guide.auto_open) return;
        setGuideAsk({ auto: true });
        hold();
        show(true);
      })
      .catch(() => {
        // No walkthrough on this server: nothing is owed.
      });
    // Once per mount: the URL case re-runs only when `?guide=` itself changes
    // (`setParams`, `show` and `hold` never change).
  }, [asked, setParams, show, hold]);

  // Back from a provider's sign-in page (`connect.ts`): `?code=` on the URL
  // and the verifier this tab saved before it left. Taken off the URL at
  // once, like `?guide=`, with the query the page had before put back; the
  // drawer opens on its settings, which finish the trade. The module is
  // fetched only when there is a code, so the shell every reader pays for
  // carries none of the key flow (`useChat.ts`).
  //
  // A `?code=` that comes with `?state=` is somebody else's return — the bank
  // page's (`pages/bank/Bank.tsx`) — and is left alone without even looking:
  // OpenRouter's PKCE sends no state, and looking would spend the slot.
  const code = params.get("state") ? null : params.get("code");
  const [connect, setConnect] = useState<ConnectAsk | null>(null);
  useEffect(() => {
    if (!code) return;
    void import("./connect").then(({ takeConnect }) => {
      const pending = takeConnect();
      // A `?code=` this tab never asked for is not the drawer's to spend.
      if (!pending) return;
      setParams({
        ...Object.fromEntries(new URLSearchParams(pending.back)),
        code: undefined,
      });
      setConnect({ code, pending });
      show(true);
    });
  }, [code, setParams, show]);

  // Back from a sign-in that a question started (`draft.ts`): the drawer opens
  // and its composer takes the question into the field. Once, on mount — the
  // composer clears the draft when it takes it.
  useEffect(() => {
    if (hasDraft()) show(true);
  }, [show]);

  // `?chat=memory` and `?chat=scheduled` — the profile's links to what the
  // assistant remembers and to when the scheduled runs go out — and
  // `?chat=settings`, the Home start card's "AI key". Read once and taken off
  // the URL like `?guide=`; the drawer opens on that view. `?chat=open` is the
  // app icon's shortcut (`manifest.webmanifest`): the drawer and nothing else.
  const view = params.get("chat");
  const [jump, setJump] = useState<Jump>(null);
  useEffect(() => {
    if (view === "open") {
      setParams({ chat: undefined });
      show(true);
      return;
    }
    if (view !== "memory" && view !== "scheduled" && view !== "settings") return;
    setParams({ chat: undefined });
    setJump(view);
    show(true);
  }, [view, setParams, show]);

  // `?thread=<id>` — a push notification's "your answer is ready" (`sw.js`)
  // lands here: the drawer opens on that conversation, and the parameter
  // comes off the URL like the others.
  useEffect(() => {
    if (!pushed) return;
    setParams({ thread: undefined });
    onThread(pushed);
  }, [pushed, setParams, onThread]);

  // `?share=<id>` — somebody sent the reader one answer (`SharedPanel`). The
  // drawer opens on it, on a phone too, over whatever page the link named.
  // Unlike the others the parameter stays on the URL while the answer is on
  // screen, so a reload shows it again; it comes off once the reader leaves
  // it, carries on from it, or shuts the drawer. `&continue=1` is a
  // "Keep asking" back from a sign-in: the thread is started for them.
  const linked = params.get("share");
  const carryOn = params.get("continue") === "1";
  const [shared, setShared] = useState<string | null>(null);
  useEffect(() => {
    if (!linked) return;
    hold();
    setShared(linked);
    show(true);
  }, [hold, linked, show]);
  const leaveShared = useCallback(() => {
    setShared(null);
    setParams({ share: undefined, continue: undefined });
  }, [setParams]);
  // Every way the drawer shuts — Close, Escape, a swipe, the nav — leaves it.
  useEffect(() => {
    if (!open && shared) leaveShared();
  }, [open, shared, leaveShared]);

  // While an answer is being written, say whether the app is on screen: a
  // finished answer is pushed to the reader's devices only when it is not.
  useOnScreenBeat(working);

  // Started once the drawer has finished its own opening read — otherwise the
  // thread it was loading would land on top of the guide's.
  const { guideStart } = chat;
  useEffect(() => {
    if (!guideAsk || !open || !ready) return;
    const ask = guideAsk;
    setGuideAsk(null);
    void guideStart(ask).catch(() => {});
  }, [guideAsk, open, ready, guideStart]);

  // The page makes room for the drawer rather than disappearing under it, and
  // it is marked on the document because the rule that does it lives in CSS
  // (`chat.css`), next to the width the drawer is sized by: the panel is fixed,
  // so nothing in the layout could otherwise know it is there. Making room
  // stops where the page would be left too narrow (`roomBeside`): past that a
  // KPI breaks mid-figure and a calendar loses its weekend, so the drawer
  // covers the page instead ("overlay"), as it always does on a phone.
  useEffect(() => {
    const root = document.documentElement;
    if (!open) {
      delete root.dataset.chat;
      return;
    }
    const nav = document.querySelector<HTMLElement>(".ag-nav");
    const side = document.querySelector<HTMLElement>(".ag-chat-panel");
    const place = () => {
      root.dataset.chat = roomBeside(side?.offsetWidth ?? 0) ? "open" : "overlay";
    };
    place();
    const watch =
      typeof ResizeObserver === "undefined" ? null : new ResizeObserver(place);
    if (nav) watch?.observe(nav);
    if (side) watch?.observe(side);
    window.addEventListener("resize", place);
    return () => {
      watch?.disconnect();
      window.removeEventListener("resize", place);
      delete root.dataset.chat;
    };
  }, [open]);

  // On a phone the assistant is one of the tab bar's destinations, so the
  // bar's other items leave it the way they leave any page: a press on one
  // closes the drawer before it navigates, and so does any route change — a
  // ticker named in an answer is a page to look at, not something to open
  // behind the drawer. The item for the page already under the drawer only
  // closes it: navigating there again would be the "same page, back to the
  // top" press, and the reader is going back to where they were reading.
  const small = usePhone();
  // Not when the address that changed the page also names what to show in the
  // drawer: a notification pressed with the chat open used to shut it.
  const seenPage = useRef(page);
  const summoned = !!(pushed || view || linked);
  useEffect(() => {
    if (!open || !small) return;
    const away = (event: MouseEvent) => {
      const item = (event.target as Element | null)?.closest(".ag-nav-item");
      if (!item || item.classList.contains("ag-nav-ask")) return;
      if (item.getAttribute("aria-current") === "page") event.preventDefault();
      show(false);
    };
    document.addEventListener("click", away, { capture: true });
    return () => document.removeEventListener("click", away, { capture: true });
  }, [open, small, show]);
  useEffect(() => {
    if (seenPage.current === page) return;
    seenPage.current = page;
    if (open && small && !summoned) show(false);
  }, [page, open, small, summoned, show]);

  useEffect(() => {
    if (!open) return;
    const onKey = (event: KeyboardEvent) => {
      if (event.key !== "Escape") return;
      // Pressed in one of the shell's cards (a guide stop, "what's new", the
      // profile nudge, the feedback dialog an import report opened), it is
      // that card's: one press puts one thing away, and the panel the guide
      // opened stays for the reader.
      // The event's target, not the focus now: the card may already have
      // closed and handed focus to the page by the time this runs.
      const from = event.target;
      if (from instanceof Element && from.closest(".ag-tour, .ag-coach, .ag-fb-scrim"))
        return;
      show(false);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, show]);

  // Opening without moving the focus leaves a keyboard reader on the page
  // behind the drawer; closing without handing it back drops them on
  // `document.body`. The panel takes it, and the launcher takes it back — the
  // launcher through a ref rather than by remembering the element, because it
  // unmounts while the panel is open and returns as a new node.
  //
  // Only a change moves it: a load that restored the drawer, open or shut, has
  // not opened anything, and should not pull the focus out of the document —
  // the skip link is a keyboard's first stop. Compared with the last value
  // rather than skipping the first run, which StrictMode runs twice.
  const panel = useRef<HTMLElement | null>(null);
  const fab = useRef<HTMLButtonElement | null>(null);
  const was = useRef(open);
  // Closing runs its exit before the panel unmounts, and a finger on the
  // header can throw it off to the right — the header only, since the
  // conversation under it has tables and code that scroll sideways.
  const presence = usePresence(open);
  // On a phone the drawer rises out of the tab bar and is pulled back down
  // into it, by the header or the handle under it; elsewhere it is thrown off
  // to the right, where it came from.
  useSwipeDismiss(panel, small ? "y" : "x", () => show(false), {
    handle: small ? ".ag-chat-head, .ag-chat-handle" : ".ag-chat-head",
    enabled: presence.mounted,
  });
  useKeyboardFit(panel, presence.mounted);
  useFieldInView(panel, presence.mounted);
  useEffect(() => {
    const to = focusMove(was.current, open);
    was.current = open;
    if (to === "panel") panel.current?.focus();
    else if (to === "fab") fab.current?.focus();
  }, [open]);

  return (
    <>
      {!open && parked && chat.guide?.active && chat.guide.step ? (
        <GuideStrip
          guide={chat.guide}
          onResume={() => {
            show(true);
            // Back on the guide's thread, which may have moved while the
            // reader looked at the page: an import there is progress.
            void chat.guideSync().catch(() => {});
          }}
          onExit={() => {
            setParked(false);
            void chat.guideFinish("abandoned_strip").catch(() => {});
          }}
        />
      ) : null}
      {!open && !(parked && chat.guide?.active && chat.guide.step) && (
        <button
          type="button"
          ref={fab}
          className="ag-ai ag-chat-fab"
          // An answer still being written while the drawer is shut turns the
          // rim, so the reader sees the assistant is at it.
          data-busy={working || undefined}
          title={t("chat.title")}
          aria-label={
            unread ? `${t("chat.title")} · ${t("chat.unread_any")}` : t("chat.title")
          }
          onClick={() => {
            wantField();
            openUp();
          }}
        >
          <Glyph name="spark" size={22} />
          {unread && (
            <span className="ag-chat-dot ag-chat-fab-dot" data-state="unread" />
          )}
        </button>
      )}
      {presence.mounted && (
        <aside
          ref={panel}
          className="ag-chat-panel"
          data-pad-host=""
          data-leaving={presence.leaving ? "" : undefined}
          role="dialog"
          aria-label={t("chat.title")}
          // Focusable only on purpose: the drawer is not modal (the page
          // behind it stays usable), so it is never a Tab stop of its own.
          tabIndex={-1}
        >
          {/* The drawer's own brand light, livelier while an answer is being
              written (`shell/ambient`; `?ambient=0` turns it off). */}
          <ChatAurora busy={busy} />
          <Suspense
            fallback={
              <div className="ag-chat-body">
                <div className="ag-skeleton" aria-hidden="true">
                  <div className="ag-skeleton-row" />
                  <div className="ag-skeleton-row" />
                  <div className="ag-skeleton-row" />
                </div>
              </div>
            }
          >
            <Panel
              chat={chat}
              connect={connect}
              onConnectTaken={() => setConnect(null)}
              jump={jump}
              onJumpTaken={() => setJump(null)}
              thread={thread}
              onThreadTaken={() => setThread(null)}
              share={shared}
              shareCarryOn={carryOn}
              onShareDone={leaveShared}
              onClose={() => show(false)}
              onPark={() => {
                show(false);
                setParked(true);
              }}
            />
          </Suspense>
        </aside>
      )}
    </>
  );
}
