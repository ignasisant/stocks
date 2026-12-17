/**
 * The decision journal, drawn: what the app proposed, on which figures, and
 * what became of it (`GET /journal`, `chat/journal.py`).
 *
 * Two places read it. Vender o reforzar's «Historial» tab lists the whole of it with
 * filters; a ticker page's header carries a small chip that opens one name's
 * entries in a side panel, so the page's own figures keep the main column.
 * Both draw the same rows from here.
 *
 * A proposal is the app's own words and the app's own numbers, and none is
 * editable — a record the reader could rewrite would stop being a record of
 * what was said. The one thing in it that is the reader's is an exit rule:
 * the line they drew for a holding, written through the assistant, which they
 * may retire (it stays, as retired) but not rewrite.
 * Entries that replaced each other are linked both ways, and a link scrolls
 * to the entry it names when that entry is in the list.
 */

import {
  type ReactNode,
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import { createPortal } from "react-dom";
import { get, send } from "../shell/api";
import { askAssistant, tickerTopic, useAssistantChanges } from "../shell/assistant";
import { useLang, useT } from "../shell/i18n";
import { Link } from "../shell/router";
import { useCurrency } from "../shell/session";
import { TickerCell } from "../shell/tickers";
import { calendarDay } from "../shell/dates";
import { useApi } from "../shell/useApi";
import { usePresence, useSwipeDismiss } from "../shell/useSheet";
import { Glyph } from "./Glyph";
import { Chip, type Tone } from "./Kpi";
import "./journal.css";
import { formatter } from "../shell/numbers";
import {
  clashWith,
  closestOf,
  gapOf,
  type Reading,
  readRule,
  type RuleQuote,
  ruleName,
  trackOf,
} from "./ruleReading";

export type JournalState =
  "open" | "followed" | "declined" | "lapsed" | "hit" | "retired";
export type JournalSource = "daily" | "review" | "chat";

export type JournalEntry = {
  id: string;
  type: "proposal" | "criterion" | "event";
  source: JournalSource;
  action: string;
  subject: string;
  ticker: string;
  line: string;
  reasons: string[];
  snapshot: Record<string, number | string | boolean | string[] | null>;
  evidence: string;
  state: JournalState;
  day: string;
  last: string;
  times: number;
  links: string[];
  updated: string;
  /** "chat" for a card answered, "ledger:<date>" for a trade that settled it. */
  settled?: string;
  /** The price read back: "then" (close on the first day shown), "d30" and
   * "d90" (% move since). Absent until a mark is due. */
  outcome?: Record<string, number>;
};

/** What became of the proposals, counted over the whole journal. */
export type JournalRecord = {
  proposed: number;
  open: number;
  followed: number;
  declined: number;
  lapsed: number;
  /** Moves whose price has been read back, and those that went their way. */
  marked?: number;
  its_way?: number;
  by_source: Record<string, Record<string, number>>;
};

export type Journal = {
  entries: JournalEntry[];
  total: number;
  states: Record<string, number>;
  record: JournalRecord;
};

/** The day a trade in the book settled the entry, or null. */
export function settledOn(entry: JournalEntry): string | null {
  const settled = entry.settled ?? "";
  return settled.startsWith("ledger:") ? settled.slice("ledger:".length) : null;
}

export const STATES: JournalState[] = [
  "open",
  "followed",
  "declined",
  "lapsed",
  "hit",
  "retired",
];

/**
 * The rules a criterion entry can carry (`journal.CRITERION_RULES`): the exit
 * rules, then the buy zones, whose names all start `buy_`.
 */
const RULES = [
  "below",
  "drawdown_cost",
  "drawdown_high",
  "weight_above",
  "revenue_growth_below",
  "gross_margin_below",
  "operating_margin_below",
  "ceo_change",
  "guidance_cut",
  "dividend_cut",
  "thesis",
  "buy_below",
  "buy_drawdown_high",
  "buy_revenue_growth_above",
  "buy_gross_margin_above",
  "buy_operating_margin_above",
  "buy_pe_fwd_below",
];
export const SOURCES: JournalSource[] = ["daily", "review", "chat"];

export function getJournal(params: { ticker?: string } = {}): Promise<Journal> {
  return get<Journal>(
    "/journal",
    params.ticker ? { ticker: params.ticker } : undefined,
  );
}

/** Take down one exit rule; it stays in the journal as retired. */
function retireRule(id: string): Promise<void> {
  return send<void>(
    "DELETE",
    `/journal/criteria/${encodeURIComponent(id)}`,
    undefined,
    {
      touches: ["/journal", "/ticker"],
    },
  );
}

/** Put back a rule just retired: the undo of `retireRule`. */
function restoreRule(id: string): Promise<void> {
  return send<void>(
    "POST",
    `/journal/criteria/${encodeURIComponent(id)}/restore`,
    undefined,
    { touches: ["/journal", "/ticker"] },
  );
}

/** Whether `entry` is a rule still standing (armed or already met). */
export function liveRule(entry: JournalEntry): boolean {
  return (
    entry.type === "criterion" && (entry.state === "open" || entry.state === "hit")
  );
}

/** Whether a criterion entry is a buy zone rather than an exit rule. */
export function buyRule(entry: JournalEntry): boolean {
  return String(entry.snapshot.rule ?? entry.action).startsWith("buy_");
}

/**
 * An exit rule in words: "a close at or below 95.00", "a 30 % loss on cost",
 * "an operating margin under 15 %, 2 quarters running", "a CEO change",
 * "the thesis breaks: …" with its pillars. A price prints with two decimals,
 * a percent with what it was given.
 */
export function ruleText(
  t: (key: string, vars?: Record<string, string | number>) => string,
  entry: Pick<JournalEntry, "action" | "snapshot">,
  lang: string,
): string {
  const rule = String(entry.snapshot.rule ?? entry.action);
  const raw = entry.snapshot.level;
  const price = rule === "below" || rule === "buy_below";
  const level =
    typeof raw === "number" && Number.isFinite(raw)
      ? formatter(lang, {
          minimumFractionDigits: price ? 2 : 0,
          maximumFractionDigits: price ? 2 : 1,
        }).format(raw)
      : String(raw ?? "");
  if (!RULES.includes(rule)) return `${rule} ${level}`;
  if (rule === "thesis") {
    const pillars = entry.snapshot.pillars;
    return t("journal.crit_thesis", {
      pillars: Array.isArray(pillars) ? pillars.join(" · ") : "",
    });
  }
  const words = t(`journal.crit_${rule}`, { level });
  const run = Number(entry.snapshot.quarters ?? 1);
  return run > 1 ? t("journal.crit_run", { rule: words, n: run }) : words;
}

/** Sell red, buy green, the rest a caution: the colour of the move proposed. */
function actionTone(action: string): Tone {
  if (action.startsWith("buy_")) return "up";
  switch (action) {
    case "sell":
    case "unwatch":
      return "down";
    case "add":
    case "buy":
    case "rebuy":
    case "watch":
      return "up";
    case "alert":
    case "consider":
    case "review":
    case "stay":
      return "flat";
    default:
      return "warn";
  }
}

// ------------------------------------------------------------------ figures

type Format = "score" | "fraction" | "percent" | "pp" | "money" | "price" | "text";

/**
 * The snapshot keys worth a line, in the order they read, each with how it
 * prints. A key not listed is plumbing (`kind`, `currency`, `held`) and is
 * not drawn. `pnl_pct` is a fraction where the Review page wrote it and a
 * percentage where a card signal did — the source decides.
 */
const FACTS: [string, Format][] = [
  ["quality", "score"],
  ["cheapness", "score"],
  ["weight", "fraction"],
  ["target_weight", "fraction"],
  ["weight_pct", "percent"],
  ["pnl_pct", "percent"],
  ["value", "money"],
  ["loss", "money"],
  ["gain_ytd", "money"],
  ["offset", "money"],
  ["price", "price"],
  ["level", "price"],
  ["above", "price"],
  ["below", "price"],
  ["gap_pct", "percent"],
  ["own_pct", "percent"],
  ["index_pct", "percent"],
  ["tilt_pp", "pp"],
  ["sector", "text"],
  ["sell_date", "text"],
  ["clear_date", "text"],
];

function figure(
  value: JournalEntry["snapshot"][string] | undefined,
  format: Format,
  lang: string,
  currency: string,
): string | null {
  if (
    value === null ||
    value === undefined ||
    typeof value === "boolean" ||
    Array.isArray(value)
  )
    return null;
  if (typeof value === "string") return value || null;
  if (!Number.isFinite(value)) return null;
  const num = (n: number, digits: number) =>
    formatter(lang, { maximumFractionDigits: digits }).format(n);
  switch (format) {
    case "score":
      return String(Math.round(value));
    case "fraction":
      return `${num(value * 100, 1)} %`;
    case "percent":
      return `${num(value, 1)} %`;
    case "pp":
      return `${value > 0 ? "+" : ""}${num(value, 1)} pp`;
    case "money":
      try {
        return formatter(lang, {
          style: "currency",
          currency,
          maximumFractionDigits: 0,
        }).format(value);
      } catch {
        return `${Math.round(value)} ${currency}`;
      }
    case "price":
      return num(value, 2);
    default:
      return String(value);
  }
}

/** The marks the price was read back at, in day order, signed as they print. */
export function priceMarks(
  entry: JournalEntry,
  lang: string,
): { days: number; shown: string }[] {
  const outcome = entry.outcome ?? {};
  return [30, 90].flatMap((days) => {
    const pct = outcome[`d${days}`];
    if (typeof pct !== "number" || !Number.isFinite(pct)) return [];
    const shown = formatter(lang, {
      maximumFractionDigits: 1,
      signDisplay: "exceptZero",
    }).format(pct);
    return [{ days, shown: `${shown} %` }];
  });
}

/**
 * The passage an event or thesis rule was met on, with where it was read and,
 * for a thesis, the pillar it went against.
 */
export function MetOn({ entry }: { entry: JournalEntry }) {
  const t = useT();
  const { quote, pillar } = entry.snapshot;
  if (entry.type !== "criterion" || typeof quote !== "string" || !quote) return null;
  const where = [entry.snapshot.source, entry.snapshot.source_day]
    .filter((part) => typeof part === "string" && part)
    .join(" · ");
  return (
    <div className="ag-jr-group">
      <h3 className="ag-jr-h">{t("journal.met_on")}</h3>
      {typeof pillar === "string" && pillar ? (
        <p className="ag-jr-sub">{t("journal.pillar_hit", { pillar })}</p>
      ) : null}
      <p className="ag-jr-quote">“{quote}”</p>
      {where ? <p className="ag-jr-sub">{where}</p> : null}
    </div>
  );
}

function PriceSince({ entry }: { entry: JournalEntry }) {
  const t = useT();
  const marks = priceMarks(entry, useLang());
  if (!marks.length) return null;
  return (
    <div className="ag-jr-group">
      <h3 className="ag-jr-h">{t("journal.since")}</h3>
      <dl className="ag-jr-facts">
        {marks.map(({ days, shown }) => (
          <div key={days} className="ag-jr-fact">
            <dt>{t("journal.since_days", { days })}</dt>
            <dd>{shown}</dd>
          </div>
        ))}
      </dl>
    </div>
  );
}

/**
 * The snapshot's figures as they print, in `FACTS` order. The currency is the
 * one the figures were taken in when the snapshot says so, else the book's.
 */
export function factRows(
  entry: JournalEntry,
  lang: string,
  base: string,
): (readonly [string, string])[] {
  const currency =
    typeof entry.snapshot.currency === "string" && entry.snapshot.currency
      ? entry.snapshot.currency
      : base;
  if (entry.type === "criterion") {
    // The level is already in the rule's words; what is left is where the
    // measure stood the day it was met — a price, or a percent of the rest —
    // or, for a fundamental rule not met yet, the last quarter it read.
    const format = entry.snapshot.rule === "below" ? "price" : "percent";
    const hit = figure(entry.snapshot.hit_value, format, lang, currency);
    if (hit !== null) return [["hit_value", hit] as const];
    const last = figure(entry.snapshot.value, "percent", lang, currency);
    return last === null ? [] : [["last_value", last] as const];
  }
  return FACTS.flatMap(([key, format]) => {
    const fmt = key === "pnl_pct" && entry.source === "review" ? "fraction" : format;
    const shown = figure(entry.snapshot[key], fmt, lang, currency);
    return shown === null ? [] : [[key, shown] as const];
  });
}

function Figures({ entry }: { entry: JournalEntry }) {
  const t = useT();
  const rows = factRows(entry, useLang(), useCurrency());
  if (!rows.length) return null;
  return (
    <div className="ag-jr-group">
      <h3 className="ag-jr-h">{t("journal.figures")}</h3>
      <dl className="ag-jr-facts">
        {rows.map(([key, shown]) => (
          <div key={key} className="ag-jr-fact">
            <dt>{t(`journal.fact_${key}`)}</dt>
            <dd>{shown}</dd>
          </div>
        ))}
      </dl>
    </div>
  );
}

/** Whether `other` came first: the earlier entry is the one replaced. */
function older(other: JournalEntry, entry: JournalEntry): boolean {
  return other.day !== entry.day
    ? other.day < entry.day
    : other.updated < entry.updated;
}

/** A reason code in the words of the surface that gave it. */
function reasonLabel(t: ReturnType<typeof useT>, entry: JournalEntry, code: string) {
  if (entry.source === "review") return t(`review.reason_${code}`);
  if (entry.source === "daily") return t(`journal.kind_${code}`);
  return code;
}

// --------------------------------------------------------------------- rows

function StateBadge({ state }: { state: JournalState }) {
  const t = useT();
  return (
    <span
      className={`ag-jr-state ag-jr-state-${state}`}
      title={t(`journal.state_${state}_help`)}
    >
      {t(`journal.state_${state}`)}
    </span>
  );
}

function Row({
  walk,
  entry,
  open,
  onToggle,
  byId,
  onJump,
  showTicker,
}: {
  walk?: string;
  entry: JournalEntry;
  open: boolean;
  onToggle: () => void;
  byId: Map<string, JournalEntry>;
  onJump: (id: string) => void;
  showTicker: boolean;
}) {
  const t = useT();
  const lang = useLang();
  const detail = `jr-${entry.id}-detail`;
  // Every row has one: "More" alone is a list of identical buttons.
  const name = `${open ? t("journal.less") : t("journal.more")}: ${t(
    `journal.action_${entry.action}`,
  )} ${entry.ticker} ${entry.day}`;
  const linked = entry.links
    .map((id) => byId.get(id))
    .filter((other): other is JournalEntry => Boolean(other));
  return (
    <li
      id={`jr-${entry.id}`}
      data-walk={walk}
      tabIndex={-1}
      className={open ? "ag-jr-row ag-jr-row-open" : "ag-jr-row"}
    >
      <span className="ag-jr-when">
        <span>{entry.day}</span>
        {entry.times > 1 ? (
          <span className="ag-jr-sub">{t("journal.shown", { n: entry.times })}</span>
        ) : null}
      </span>
      <span className="ag-jr-what">
        <Chip
          chip={{
            text: t(`journal.action_${entry.action}`),
            tone: actionTone(entry.action),
          }}
        />
        {showTicker && entry.ticker ? (
          <TickerCell ticker={entry.ticker} name={false} className="ag-jr-tick" />
        ) : null}
      </span>
      <span className="ag-jr-line">
        <span className="ag-jr-text">
          {(entry.type === "criterion" ? ruleText(t, entry, lang) : "") ||
            entry.line ||
            entry.reasons.map((code) => reasonLabel(t, entry, code)).join(" · ") ||
            "—"}
        </span>
        <span className="ag-jr-sub">{t(`journal.source_${entry.source}`)}</span>
      </span>
      <span className="ag-jr-end">
        <StateBadge state={entry.state} />
        <button
          type="button"
          className="ag-jr-fold"
          aria-expanded={open}
          aria-controls={detail}
          aria-label={name}
          title={open ? t("journal.less") : t("journal.more")}
          onClick={onToggle}
        >
          <span className="ag-jr-chevron" aria-hidden="true" />
        </button>
      </span>
      {open ? (
        <div id={detail} className="ag-jr-detail">
          {/* Without a line of its own the row already reads its reasons. */}
          {entry.line && entry.reasons.length ? (
            <div className="ag-jr-group">
              <h3 className="ag-jr-h">{t("journal.reasons")}</h3>
              <ul className="ag-jr-reasons">
                {entry.reasons.map((code) => (
                  <li key={code}>{reasonLabel(t, entry, code)}</li>
                ))}
              </ul>
            </div>
          ) : null}
          <Figures entry={entry} />
          <MetOn entry={entry} />
          <PriceSince entry={entry} />
          {entry.evidence ? (
            <div className="ag-jr-group">
              <h3 className="ag-jr-h">
                {entry.type === "criterion"
                  ? t("journal.thesis")
                  : t("journal.evidence")}
              </h3>
              <p className="ag-jr-quote">{entry.evidence}</p>
            </div>
          ) : null}
          <p className="ag-jr-sub">
            {entry.last !== entry.day
              ? t("journal.span", { from: entry.day, to: entry.last })
              : entry.day}
            {" · "}
            {settledOn(entry)
              ? t("journal.settled_ledger", { date: settledOn(entry) ?? "" })
              : t(`journal.state_${entry.state}_help`)}
          </p>
          {linked.length ? (
            <ul className="ag-jr-links">
              {linked.map((other) => (
                <li key={other.id}>
                  <span className="ag-jr-sub">
                    {older(other, entry)
                      ? t("journal.replaces")
                      : t("journal.replaced_by")}
                  </span>
                  <button
                    type="button"
                    className="ag-jr-link"
                    onClick={() => onJump(other.id)}
                  >
                    {t(`journal.action_${other.action}`)} · {other.day}
                  </button>
                </li>
              ))}
            </ul>
          ) : null}
        </div>
      ) : null}
    </li>
  );
}

/**
 * The rows, with their unfolded set and the links between them. A link to an
 * entry folded shut unfolds it and scrolls it into view.
 */
export function JournalList({
  entries,
  showTicker = true,
  walk,
}: {
  entries: JournalEntry[];
  showTicker?: boolean;
  /** The `data-walk` anchor of the list's first row (`shell/pageTours.ts`). */
  walk?: string;
}) {
  const byId = useMemo(() => new Map(entries.map((e) => [e.id, e])), [entries]);
  const [open, setOpen] = useState<Set<string>>(() => new Set());

  const toggle = useCallback((id: string) => {
    setOpen((was) => {
      const next = new Set(was);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  }, []);

  // The row is always in the list (only its detail folds), so the jump can
  // land at once. Focus goes with the eye: a keyboard reader who followed the
  // link is now on the entry it named, not still on the link.
  const onJump = useCallback((id: string) => {
    setOpen((was) => new Set(was).add(id));
    const row = document.getElementById(`jr-${id}`);
    if (!row) return;
    const still = window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
    row.focus({ preventScroll: true });
    row.scrollIntoView({ block: "nearest", behavior: still ? "auto" : "smooth" });
  }, []);

  return (
    <ol className="ag-jr-list">
      {entries.map((entry, at) => (
        <Row
          key={entry.id}
          walk={at === 0 ? walk : undefined}
          entry={entry}
          open={open.has(entry.id)}
          onToggle={() => toggle(entry.id)}
          byId={byId}
          onJump={onJump}
          showTicker={showTicker}
        />
      ))}
    </ol>
  );
}

// -------------------------------------------------------- the ticker's chip

const noReload = () => {};

/** A line of the reader's buy checklist, already in words (`/ticker/{s}/entry`). */
export type ChecklistLine = {
  rule: string;
  level: number;
  /** The line as the reader wrote it: "Operating margin ≥ 10 %". */
  text: string;
  /** Today's figure, formatted; null when there is none. */
  shown: string | null;
  state: "pass" | "fail" | "unknown";
};

/** What the ticker page lends the panel to read the rules against. */
export type RulesContext = {
  quote: RuleQuote | null;
  /** The buy checklist on this name; null when the reader has none. */
  checklist?: () => Promise<ChecklistLine[] | null>;
};

const noChecklist = () => Promise.resolve(null);

/**
 * A ticker's journal, as a row of the header's "More" menu and the side
 * panel the row opens. `label` is null while the journal is loading or
 * failed, and when there is nothing to show: with nothing on this name the
 * row is offered only for a holding, as "Exit rules" — the panel is where the
 * reader writes theirs, and a name they do not own has nothing to exit.
 * `panel` stays drawn wherever the hook is used, so it outlives the menu that
 * opened it.
 */
const NO_ENTRIES: JournalEntry[] = [];

export function useTickerJournal(
  ticker: string,
  name = "",
  held = false,
  context: RulesContext | null = null,
): {
  label: string | null;
  count: number;
  /** The journal's entries on this name; empty until it answers. */
  entries: JournalEntry[];
  open: () => void;
  panel: ReactNode;
} {
  const t = useT();
  // Rules approved in the chat beside it: read again, past the memo.
  const saved = useAssistantChanges("set_criteria");
  const query = useApi(() => getJournal({ ticker }), [ticker, saved]);
  const [shown, setShown] = useState(false);
  const close = useCallback(() => setShown(false), []);
  const open = useCallback(() => setShown(true), []);
  const presence = usePresence(shown);
  // A re-read (a rule retired here, one saved from the chat) goes back to
  // "loading": the last journal stays drawn meanwhile, so neither the row
  // nor an open panel blinks out under the reader.
  const last = useRef<{ ticker: string; journal: Journal } | null>(null);
  if (query.state === "loaded") last.current = { ticker, journal: query.data };
  const journal = last.current?.ticker === ticker ? last.current.journal : null;
  const reload = query.state === "loaded" ? query.reload : noReload;
  const offered = !!journal && (journal.total > 0 || held);
  return {
    label: !offered
      ? null
      : journal.total
        ? t("journal.title")
        : t("journal.chip_none"),
    count: journal?.total ?? 0,
    entries: journal?.entries ?? NO_ENTRIES,
    open,
    panel:
      offered && presence.mounted ? (
        <JournalPanel
          ticker={ticker}
          name={name}
          held={held}
          journal={journal}
          quote={context?.quote ?? null}
          checklist={context?.checklist ?? noChecklist}
          onClose={close}
          onChange={reload}
          leaving={presence.leaving}
        />
      ) : null,
  };
}

/**
 * The name the assistant is asked to write rules for: the journal's own key,
 * which the proposal must come back with, plus the company. A broker code
 * alone sends the research after whatever else trades under it — Revolut's
 * RCF is Teleperformance, and the web's RCF is an Indian fertiliser maker.
 */
export function rulesSubject(ticker: string, name = ""): string {
  const company = name.trim();
  return company && company.toUpperCase() !== ticker.toUpperCase()
    ? `${ticker} (${company})`
    : ticker;
}

type Say = (key: string, vars?: Record<string, string | number>) => string;

const UNDO_MS = 8000;

/** Today's figure for a rule, in its own unit. */
function todayFigure(reading: Reading, lang: string): string {
  const value = reading.value ?? 0;
  if (reading.unit === "price") {
    return formatter(lang, {
      minimumFractionDigits: 2,
      maximumFractionDigits: 2,
    }).format(value);
  }
  const shown = formatter(lang, { maximumFractionDigits: 1 }).format(value);
  return reading.unit === "x" ? `${shown}×` : `${shown} %`;
}

/** The small line under a rule: where it stands today, or why it cannot say. */
function nowText(t: Say, entry: JournalEntry, reading: Reading, lang: string): string {
  if (reading.kind === "watch" || (reading.kind === "met" && reading.value === null)) {
    return reading.group === "news" ? t("journal.read_news") : t("journal.read_book");
  }
  if (reading.value === null) {
    return reading.checked ||
      reading.group !== "daily" ||
      ruleName(entry) === "buy_pe_fwd_below"
      ? t("journal.read_pending")
      : "";
  }
  const value = todayFigure(reading, lang);
  if (reading.checked) return t("journal.read_last", { value });
  if (ruleName(entry) === "weight_above") return t("journal.read_weight", { value });
  return reading.unit === "pct"
    ? t("journal.read_drawdown", { value })
    : t("journal.read_today", { value });
}

/** How far the line is, beside the track: "Has to fall 6.4 %", "2 points to go". */
function gapText(t: Say, entry: JournalEntry, reading: Reading, lang: string): string {
  if (reading.kind === "met") {
    const day = entry.snapshot.hit_day;
    return typeof day === "string" && day
      ? t("journal.read_hit_on", { day: calendarDay(day, lang) })
      : "";
  }
  if (reading.onLine) {
    return reading.checked ? t("journal.read_on_line_slow") : t("journal.read_on_line");
  }
  const gap = gapOf(reading);
  return gap
    ? t(gap.key, { n: formatter(lang, { maximumFractionDigits: 1 }).format(gap.n) })
    : "";
}

const GROUPS = ["daily", "quarter", "news"] as const;

const lowerFirst = (text: string) => text.charAt(0).toLocaleLowerCase() + text.slice(1);

/** One rule, as the chat is asked to review it: the words and today beside them. */
function reviewLine(
  t: Say,
  entry: JournalEntry,
  reading: Reading,
  lang: string,
): string {
  const now = [nowText(t, entry, reading, lang), gapText(t, entry, reading, lang)]
    .filter(Boolean)
    .join(", ");
  return `- ${ruleText(t, entry, lang)}${now ? ` (${now})` : ""}`;
}

/**
 * Retiring with an Undo: the row leaves at the press, the journal is re-read
 * behind it (`onChange`), and a refusal puts it back. The Undo takes the
 * focus, since the row it was on has gone, and lapses after a while — never
 * from under the focus. `RetireNotes` draws it and any failure.
 */
export function useRetire(onChange: () => void) {
  const [failed, setFailed] = useState<"retire" | "restore" | null>(null);
  const [gone, setGone] = useState<readonly string[]>([]);
  const [undo, setUndo] = useState<{ id: string; words: string } | null>(null);
  const undoButton = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    if (!undo) return;
    undoButton.current?.focus();
    let timer = 0;
    const expire = () => {
      if (document.activeElement === undoButton.current) {
        timer = window.setTimeout(expire, UNDO_MS);
      } else setUndo(null);
    };
    timer = window.setTimeout(expire, UNDO_MS);
    return () => window.clearTimeout(timer);
  }, [undo]);

  const retire = (id: string, words: string) => {
    setFailed(null);
    setUndo(null);
    setGone((ids) => [...ids, id]);
    retireRule(id)
      .then(() => {
        setUndo({ id, words });
        onChange();
      })
      .catch(() => {
        setFailed("retire");
        setGone((ids) => ids.filter((one) => one !== id));
      });
  };
  const putBack = (id: string) => {
    setUndo(null);
    setFailed(null);
    restoreRule(id)
      .then(() => {
        setGone((ids) => ids.filter((one) => one !== id));
        onChange();
      })
      .catch(() => setFailed("restore"));
  };
  return { gone, retire, notes: { failed, undo, undoButton, putBack } };
}

/** The Undo after a retire, and the line when a retire or its undo failed. */
export function RetireNotes({
  failed,
  undo,
  undoButton,
  putBack,
}: ReturnType<typeof useRetire>["notes"]) {
  const t = useT();
  return (
    <>
      <div className="ag-jr-undo" role="status">
        {undo ? (
          <>
            <span>{t("journal.retired_note", { rule: undo.words })}</span>
            <button
              ref={undoButton}
              type="button"
              className="ag-jr-btn ag-jr-btn-accent"
              onClick={() => putBack(undo.id)}
            >
              {t("journal.undo")}
            </button>
          </>
        ) : null}
      </div>
      {failed ? (
        <p className="ag-jr-rules-error" role="alert">
          {t(failed === "retire" ? "journal.criteria_failed" : "journal.undo_failed")}
        </p>
      ) : null}
    </>
  );
}

/**
 * One rule read against today: the words, where it stands, a track to the
 * line, and a ⋯ menu to change it through the assistant or retire it. `chip`
 * stands in for the reading's own state, `note` adds a line under the track
 * and `written` heads the menu (a page that knows more about the rule than
 * the panel does).
 */
export function RuleRow({
  rule,
  reading,
  subject,
  menu,
  onMenu,
  onAsk,
  onRetire,
  chip,
  note,
  written,
}: {
  rule: JournalEntry;
  reading: Reading;
  subject: string;
  menu: boolean;
  onMenu: () => void;
  onAsk: (text: string) => void;
  onRetire: (words: string) => void;
  chip?: { kind: string; label: string };
  note?: ReactNode;
  /** When the rule was written, at the head of its menu. */
  written?: string;
}) {
  const t = useT();
  const lang = useLang();
  const words = ruleText(t, rule, lang);
  const now = nowText(t, rule, reading, lang);
  const gap = gapText(t, rule, reading, lang);
  const track = trackOf(reading);
  const side = buyRule(rule) ? "buy" : "exit";
  const acts = `ag-jr-acts-${rule.id}`;
  return (
    <li className="ag-jr-rule" data-side={side}>
      <span className="ag-jr-rule-what">
        <span className="ag-jr-rule-text">{words}</span>
        {now ? <span className="ag-jr-rule-now">{now}</span> : null}
      </span>
      <span
        className="ag-jr-reading"
        data-kind={chip?.kind ?? reading.kind}
        data-side={side}
      >
        {chip ? (
          chip.label
        ) : (
          <>
            {reading.kind === "met" ? <Glyph name="check" size={12} /> : null}
            {reading.kind === "met"
              ? t("journal.state_hit")
              : t(`journal.reading_${reading.kind}`)}
          </>
        )}
      </span>
      <button
        type="button"
        className="ag-jr-more"
        aria-expanded={menu}
        aria-controls={acts}
        aria-label={`${t("journal.rule_options")}: ${words}`}
        title={t("journal.rule_options")}
        onClick={onMenu}
      >
        <Glyph name="more" size={16} />
      </button>
      {track || gap ? (
        <span className="ag-jr-track-row">
          {track ? (
            <span className="ag-jr-track" aria-hidden="true">
              <span
                className="ag-jr-track-zone"
                style={{
                  left: `${track.from * 100}%`,
                  width: `${(track.to - track.from) * 100}%`,
                }}
              />
              <span
                className="ag-jr-track-tick"
                style={{ left: `${track.level * 100}%` }}
              />
              <span
                className="ag-jr-track-dot"
                style={{ left: `${track.value * 100}%` }}
              />
            </span>
          ) : (
            <span className="ag-jr-track ag-jr-track-empty" aria-hidden="true" />
          )}
          {gap ? <span className="ag-jr-gap">{gap}</span> : null}
        </span>
      ) : null}
      {note ? <span className="ag-jr-rule-note">{note}</span> : null}
      {menu ? (
        <span id={acts} className="ag-jr-rule-acts">
          {written ? <small className="ag-jr-written">{written}</small> : null}
          <button
            type="button"
            className="ag-jr-btn ag-jr-btn-accent"
            onClick={() =>
              onAsk(
                t("journal.rule_prompt", {
                  ticker: subject,
                  rule: words,
                  now: [now, gap].filter(Boolean).join(", ") || "—",
                }),
              )
            }
          >
            {t("journal.rule_change")}
          </button>
          <button
            type="button"
            className="ag-jr-btn"
            aria-label={`${t("journal.criteria_retire")}: ${words}`}
            onClick={() => onRetire(words)}
          >
            {t("journal.criteria_retire")}
          </button>
        </span>
      ) : null}
    </li>
  );
}

/** Rules grouped by when they are read; a heading only when there is more than one. */
export function ruleGroups(
  t: Say,
  rules: readonly JournalEntry[],
  read: (rule: JournalEntry) => Reading,
  row: (rule: JournalEntry) => ReactNode,
): ReactNode {
  const groups = GROUPS.map((group) => ({
    group,
    rows: rules.filter((rule) => read(rule).group === group),
  })).filter(({ rows }) => rows.length);
  return groups.map(({ group, rows }) => (
    <div key={group} className="ag-jr-group-rules">
      {groups.length > 1 ? (
        <p className="ag-jr-group-h">{t(`journal.group_${group}`)}</p>
      ) : null}
      <ul className="ag-jr-rule-list">{rows.map(row)}</ul>
    </div>
  ));
}

/** The checklist every buy or add is held to, line by line against today. */
export function Checklist({ lines }: { lines: readonly ChecklistLine[] }) {
  const t = useT();
  const failing = lines.filter((line) => line.state === "fail").length;
  return (
    <div className="ag-jr-check">
      <p className="ag-jr-check-h">
        <span>{t("journal.checklist_title")}</span>
        <span className="ag-jr-check-meta">
          {failing
            ? t("journal.checklist_fails", { n: failing, total: lines.length })
            : t("journal.checklist_pass")}
        </span>
      </p>
      <ul className="ag-jr-check-list">
        {lines.map((line) => (
          <li key={line.rule} data-state={line.state}>
            <span className="ag-jr-check-mark" aria-hidden="true">
              {line.state === "pass" ? "✓" : line.state === "fail" ? "✗" : "–"}
            </span>
            <span className="ag-jr-check-text">
              <span className="ag-sr">{t(`journal.check_${line.state}`)} </span>
              {line.text}
            </span>
            <span className="ag-jr-check-value">
              {line.shown ?? t("journal.check_no_value")}
            </span>
          </li>
        ))}
      </ul>
      <Link page="plan" params={{ tab: "rules" }} className="ag-jr-all">
        {t("journal.checklist_edit")}
      </Link>
    </div>
  );
}

/**
 * The reader's rules on this name, at the panel's head, each read against
 * today: the figure now, how far the line is, a track that shows it, and a
 * state — met (only once the server says so), near, far, waiting for the
 * next results, or watched in the news. The buy side opens on a verdict and
 * closes on the checklist every buy is held to, with a note where a rule asks
 * for less than that list. A holder sees the exit side first; a name not held
 * keeps its exit side to one line until it is bought.
 *
 * Retiring takes one press and leaves an Undo in its place for a few seconds;
 * changing a rule goes through the assistant, which drafts it as a card the
 * reader approves, so a rule is never saved that they did not see.
 */
export function RulesBlock({
  ticker,
  name = "",
  held = false,
  rules,
  quote = null,
  checklist = null,
  onChange,
  onAsk,
}: {
  ticker: string;
  name?: string;
  held?: boolean;
  rules: JournalEntry[];
  quote?: RuleQuote | null;
  checklist?: ChecklistLine[] | null;
  onChange: () => void;
  onAsk: () => void;
}) {
  const t = useT();
  const lang = useLang();
  const [menu, setMenu] = useState<string | null>(null);
  const { gone, retire: retireId, notes } = useRetire(onChange);

  const subject = rulesSubject(ticker, name);
  const topic = tickerTopic(ticker);
  const ask = (text: string) => {
    askAssistant(text, { topic });
    onAsk();
  };
  const retire = (rule: JournalEntry, words: string) => {
    setMenu(null);
    retireId(rule.id, words);
  };

  const standing = rules.filter((rule) => !gone.includes(rule.id));
  const read = (rule: JournalEntry) =>
    readRule(rule, quote, rule.ticker.toUpperCase() === ticker.toUpperCase());
  const exits = standing.filter((rule) => !buyRule(rule));
  const buys = standing.filter(buyRule);

  const row = (rule: JournalEntry) => (
    <RuleRow
      key={rule.id}
      rule={rule}
      reading={read(rule)}
      subject={subject}
      menu={menu === rule.id}
      onMenu={() => setMenu((open) => (open === rule.id ? null : rule.id))}
      onAsk={ask}
      onRetire={(words) => retire(rule, words)}
    />
  );
  const list = (own: JournalEntry[]) => ruleGroups(t, own, read, row);

  const verdict = () => {
    if (!buys.length) return null;
    // In the order the rows below are drawn, so pip and row line up.
    const reads = GROUPS.flatMap((group) =>
      buys
        .map((rule) => ({ rule, reading: read(rule) }))
        .filter(({ reading }) => reading.group === group),
    );
    const met = reads.filter(({ reading }) => reading.kind === "met").length;
    const closest = closestOf(reads);
    const head = met === reads.length ? "all" : met > 0 ? "some" : "none";
    const near = closest ? gapText(t, closest.rule, closest.reading, lang) : "";
    const hint = closest
      ? t("journal.closest", {
          rule: ruleText(t, closest.rule, lang),
          gap: near ? lowerFirst(near) : t(`journal.reading_${closest.reading.kind}`),
        })
      : met === reads.length && checklist?.length
        ? t("journal.verdict_check")
        : "";
    return (
      <div className="ag-jr-verdict">
        <p className="ag-jr-verdict-line">
          <strong>{t(`journal.verdict_${head}`)}</strong>
          <span className="ag-jr-verdict-count">
            {t("journal.verdict_count", { met, total: reads.length })}
          </span>
        </p>
        <span className="ag-jr-pips" aria-hidden="true">
          {reads.map(({ rule, reading }) => (
            <i key={rule.id} data-kind={reading.kind} />
          ))}
        </span>
        {hint ? <p className="ag-jr-hint">{hint}</p> : null}
      </div>
    );
  };

  const clash = (() => {
    for (const rule of buys) {
      const line = clashWith(rule, checklist ?? []);
      if (line) return { rule, line, words: ruleText(t, rule, lang) };
    }
    return null;
  })();

  const exitSide = exits.length ? (
    <section className="ag-jr-rules" aria-labelledby="ag-jr-criteria-h">
      <h3 id="ag-jr-criteria-h" className="ag-jr-h">
        {t("journal.criteria_title")}
      </h3>
      {list(exits)}
    </section>
  ) : held ? (
    <section className="ag-jr-rules" aria-labelledby="ag-jr-criteria-h">
      <h3 id="ag-jr-criteria-h" className="ag-jr-h">
        {t("journal.criteria_title")}
      </h3>
      <p className="ag-jr-rules-empty">{t("journal.criteria_empty")}</p>
      <button
        type="button"
        className="ag-jr-propose"
        onClick={() => ask(t("journal.criteria_prompt", { ticker: subject }))}
      >
        {t("journal.criteria_propose")}
      </button>
    </section>
  ) : (
    // Not held: nothing to exit yet, so one line rather than an empty section.
    <section className="ag-jr-later" aria-labelledby="ag-jr-criteria-h">
      <h3 id="ag-jr-criteria-h" className="ag-jr-h">
        {t("journal.criteria_title")}
      </h3>
      <p>{t("journal.criteria_later")}</p>
      <button
        type="button"
        className="ag-jr-btn"
        onClick={() => ask(t("journal.criteria_prompt", { ticker: subject }))}
      >
        {t("journal.criteria_now")}
      </button>
    </section>
  );

  const buySide = (
    <section className="ag-jr-rules" aria-labelledby="ag-jr-entry-h">
      <h3 id="ag-jr-entry-h" className="ag-jr-h">
        {held ? t("journal.entry_title_held") : t("journal.entry_title")}
      </h3>
      {buys.length ? (
        <>
          {verdict()}
          {list(buys)}
        </>
      ) : (
        <>
          <p className="ag-jr-rules-empty">{t("journal.entry_empty")}</p>
          <button
            type="button"
            className="ag-jr-propose"
            onClick={() => ask(t("journal.entry_prompt", { ticker: subject }))}
          >
            {t("journal.entry_propose")}
          </button>
        </>
      )}
      {clash ? (
        <div className="ag-jr-clash" role="note">
          <p>{t("journal.clash", { rule: clash.words, check: clash.line.text })}</p>
          <button
            type="button"
            className="ag-jr-btn ag-jr-btn-accent"
            onClick={() =>
              ask(
                t("journal.clash_prompt", {
                  ticker: subject,
                  rule: clash.words,
                  check: clash.line.text,
                }),
              )
            }
          >
            {t("journal.clash_fix")}
          </button>
        </div>
      ) : null}
      {checklist?.length ? <Checklist lines={checklist} /> : null}
    </section>
  );

  return (
    <>
      <RetireNotes {...notes} />
      {held ? (
        <>
          {exitSide}
          {buySide}
        </>
      ) : (
        <>
          {buySide}
          {exitSide}
        </>
      )}
    </>
  );
}

/**
 * The side panel, portalled to the body for the same reason the Review
 * dialog is: `.ag-main` is a size container, and a container is the
 * containing block of a `position: fixed` inside it. Esc, the backdrop and
 * Close all close; focus goes to Close and back to the chip after.
 */
function JournalPanel({
  ticker,
  name,
  held,
  journal,
  quote,
  checklist,
  onClose,
  onChange,
  leaving,
}: {
  ticker: string;
  name: string;
  held: boolean;
  journal: Journal;
  quote: RuleQuote | null;
  checklist: () => Promise<ChecklistLine[] | null>;
  onClose: () => void;
  onChange: () => void;
  leaving: boolean;
}) {
  const t = useT();
  const lang = useLang();
  const shut = useRef<HTMLButtonElement>(null);
  const sheet = useRef<HTMLElement>(null);
  // Thrown back off the edge it came in from, by a finger.
  useSwipeDismiss(sheet, "x", onClose);
  // Read when the panel opens, not with the page: only the panel draws it.
  const lines = useApi(checklist, [checklist]);

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") onClose();
      // Modal means modal: Tab cycles inside the panel instead of walking off
      // into the page the veil covers.
      if (event.key !== "Tab" || !sheet.current) return;
      const stops = sheet.current.querySelectorAll<HTMLElement>(
        'a[href], button:not([disabled]), [tabindex]:not([tabindex="-1"])',
      );
      const first = stops[0];
      const last = stops[stops.length - 1];
      if (!first || !last) return;
      const here = document.activeElement;
      if (event.shiftKey && (here === first || !sheet.current.contains(here))) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && (here === last || !sheet.current.contains(here))) {
        event.preventDefault();
        first.focus();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  useEffect(() => {
    const before = document.activeElement as HTMLElement | null;
    shut.current?.focus();
    return () => before?.focus?.();
  }, []);

  const rules = journal.entries.filter(liveRule);
  // The whole set, with today beside each, for the assistant to look over.
  const review = () => {
    const text = rules
      .map((rule) =>
        reviewLine(
          t,
          rule,
          readRule(rule, quote, rule.ticker.toUpperCase() === ticker.toUpperCase()),
          lang,
        ),
      )
      .join("\n");
    askAssistant(
      t("journal.review_prompt", { ticker: rulesSubject(ticker, name), rules: text }),
      { topic: tickerTopic(ticker) },
    );
    onClose();
  };

  const title = t("journal.panel_title", { ticker });
  return createPortal(
    <div
      className="ag-jr-veil"
      data-leaving={leaving ? "" : undefined}
      onClick={(event) => {
        if (event.target === event.currentTarget) onClose();
      }}
    >
      <aside
        ref={sheet}
        className="ag-jr-panel"
        role="dialog"
        aria-modal="true"
        aria-label={title}
      >
        <header className="ag-jr-panel-head">
          <h2 className="ag-jr-panel-title">{title}</h2>
          <button
            ref={shut}
            type="button"
            className="ag-x"
            aria-label={t("journal.close")}
            title={t("journal.close")}
            onClick={onClose}
          >
            <Glyph name="close" size={16} />
          </button>
        </header>
        <div className="ag-jr-panel-body">
          <RulesBlock
            ticker={ticker}
            name={name}
            held={held}
            rules={rules}
            quote={quote}
            checklist={lines.state === "loaded" ? lines.data : null}
            onChange={onChange}
            onAsk={onClose}
          />
          {/* A live rule is drawn above; a retired one stays a row below. */}
          <JournalList
            entries={journal.entries.filter((entry) => !liveRule(entry))}
            showTicker={false}
          />
        </div>
        <footer className="ag-jr-panel-foot">
          {rules.length ? (
            <button type="button" className="ag-jr-propose" onClick={review}>
              {t("journal.review_rules")}
            </button>
          ) : null}
          {/* Leaving the page unmounts the panel with it. */}
          <Link page="review" params={{ tab: "journal" }} className="ag-jr-all">
            {t("journal.all")}
          </Link>
        </footer>
      </aside>
    </div>,
    document.body,
  );
}
