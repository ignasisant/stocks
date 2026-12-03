/**
 * Mi plan → Reglas, "Por posición": what the book holds today, heaviest
 * first, each name with its exit and buy rules (`GET /journal/coverage`).
 *
 * The tiles count what is still to do — rules met and waiting on a decision,
 * names with no rule or without the thesis or price exit their kind needs,
 * rules due a second look, names with no buy zone — and each filters the list.
 * A row opens on its rules and what to do with each: sell or add on one that
 * was met, rework one that went stale, retire (with an Undo). Writing goes
 * through the assistant, which drafts a card the reader approves, so the
 * drafting buttons only open the chat with the right question.
 */

import { type ReactNode, useState } from "react";
import type { Coverage, CoverageRow, CoverageRule } from "../../api.gen";
import { askAssistant, tickerTopic } from "../../shell/assistant";
import { calendarDay } from "../../shell/dates";
import { useLang, useT } from "../../shell/i18n";
import { Loaded, Skeleton } from "../../shell/Layout";
import { formatter } from "../../shell/numbers";
import { Link } from "../../shell/router";
import { useCurrency } from "../../shell/session";
import { TickerCell, useTickerProfile } from "../../shell/tickers";
import { type Query, useApi } from "../../shell/useApi";
import { Glyph } from "../../ui/Glyph";
import {
  Checklist,
  type JournalEntry,
  RetireNotes,
  RuleRow,
  ruleGroups,
  rulesSubject,
  ruleText,
  useRetire,
} from "../../ui/Journal";
import { Kpi, KpiGrid } from "../../ui/Kpi";
import { readRule, type RuleQuote } from "../../ui/ruleReading";
import { Inline } from "../../ui/Settings";
import { checklistLines } from "../review/format";
import { getEntryFit, getQuote } from "../ticker/data";
import "./journalRules.css";

type Say = (key: string, vars?: Record<string, string | number>) => string;
type Family = CoverageRule["family"];
type Status = CoverageRow["status"];
type Filter = "all" | "hit" | "none" | "gap" | "review" | "no_buy";

const FAMILIES: Family[] = ["thesis", "price", "fundamental", "event", "buy"];
/** The bar's order: done first, then what asks for the reader. */
const BAR: Status[] = ["ok", "review", "hit", "gap", "none"];
const DAY_MS = 86_400_000;

const flagged = (rule: CoverageRule) => rule.state === "open" && rule.flag !== null;
/** No exit rule at all; buy rules alone do not cover a holding. */
const bare = (row: CoverageRow) => !row.rules.some((rule) => rule.side === "exit");
/** Read from what is missing, not the status: a met rule outranks a gap there. */
const short = (row: CoverageRow) => row.missing.length > 0;

const FILTERS: Record<Exclude<Filter, "all">, (row: CoverageRow) => boolean> = {
  hit: (row) => row.status === "hit",
  none: bare,
  gap: (row) => !bare(row) && short(row),
  review: (row) => row.rules.some(flagged),
  no_buy: (row) => !row.rules.some((rule) => rule.side === "buy"),
};

/** "a", "a and b", "a, b and c". */
function listed(t: Say, words: string[]): string {
  if (words.length < 2) return words.join("");
  return t("journal.cov_and", {
    a: words.slice(0, -1).join(", "),
    b: words[words.length - 1] ?? "",
  });
}

/** The question a missing family is drafted with; each one opens the rules form. */
export function draftKey(row: CoverageRow): string {
  const thesis = row.missing.includes("thesis");
  const price = row.missing.includes("price");
  if (bare(row) || (thesis && price)) return "journal.criteria_prompt";
  if (thesis) return "journal.thesis_prompt";
  if (price) return "journal.price_prompt";
  return "journal.entry_prompt";
}

/** A coverage rule in the journal's shape, for the panel's reading and words. */
function asEntry(rule: CoverageRule): JournalEntry {
  return {
    id: rule.id,
    type: "criterion",
    source: "chat",
    action: rule.rule,
    subject: rule.ticker,
    ticker: rule.ticker,
    line: "",
    reasons: [],
    snapshot: {
      rule: rule.rule,
      level: rule.level,
      quarters: rule.quarters,
      pillars: rule.pillars,
      checked: rule.checked,
      value: rule.last_value,
    },
    evidence: "",
    state: rule.state,
    day: rule.since,
    last: rule.since,
    times: 1,
    links: [],
    updated: rule.since,
  };
}

function ruleWords(t: Say, rule: CoverageRule, lang: string): string {
  return ruleText(
    t,
    {
      action: rule.rule,
      snapshot: {
        rule: rule.rule,
        level: rule.level,
        quarters: rule.quarters,
        pillars: rule.pillars,
      },
    },
    lang,
  );
}

/**
 * Where the rules by holding stand, for the tab's index: rules met and waiting
 * on a decision, holdings with no exit rule, and the share of the book whose
 * rules are complete — the board's first three tiles.
 */
export function tally(coverage: Coverage) {
  return {
    rows: coverage.rows.length,
    hit: coverage.rows.reduce(
      (sum, row) => sum + row.rules.filter((rule) => rule.state === "hit").length,
      0,
    ),
    bare: coverage.rows.filter(bare).length,
    covered: Math.round(coverage.summary.covered * 100),
  };
}

/**
 * The rules by holding in one word, most pressing first: rules met and
 * waiting on a decision, then holdings with no exit rule, else how much of
 * the book is covered.
 */
export function eachStands(
  t: Say,
  query: Query<Coverage>,
): { value: string; warn?: boolean } {
  if (query.state !== "loaded") return { value: "—" };
  const { rows, hit, bare, covered } = tally(query.data);
  if (!rows) return { value: t("profile.rules_idx_empty") };
  if (hit) return { value: t("profile.rules_idx_hit", { n: hit }), warn: true };
  if (bare) return { value: t("profile.rules_idx_bare", { n: bare }), warn: true };
  return { value: t("profile.rules_idx_covered", { pct: covered }) };
}

/** The board, on `GET /journal/coverage` read by the tab so its index shares it. */
export function JournalRules({ query }: { query: Query<Coverage> }) {
  return (
    <section className="jc">
      <Loaded
        query={query}
        skeleton={
          <div className="pr-cardbody">
            <Skeleton rows={5} />
          </div>
        }
      >
        {(coverage) => (
          <RulesBoard
            coverage={coverage}
            reload={query.state === "loaded" ? query.reload : () => {}}
          />
        )}
      </Loaded>
    </section>
  );
}

export function RulesBoard({
  coverage,
  reload,
}: {
  coverage: Coverage;
  reload: () => void;
}) {
  const t = useT();
  const lang = useLang();
  const [filter, setFilter] = useState<Filter>("all");
  const [open, setOpen] = useState<string | null>(null);
  const { gone, retire, notes } = useRetire(reload);
  const rows = coverage.rows.map((row) => ({
    ...row,
    rules: row.rules.filter((rule) => !gone.includes(rule.id)),
  }));
  const heaviest = rows.find(short);
  const profile = useTickerProfile(heaviest?.ticker ?? "");

  if (!rows.length) {
    return (
      <div className="pr-cardbody">
        <p className="pr-hint">{t("journal.cov_empty")}</p>
      </div>
    );
  }

  const total = rows.reduce((sum, row) => sum + (row.weight ?? 0), 0);
  const pct = (part: number) => (total ? Math.round((part / total) * 100) : 0);
  const weightOf = (some: CoverageRow[]) =>
    some.reduce((sum, row) => sum + (row.weight ?? 0), 0);
  const count = (key: Exclude<Filter, "all">) => rows.filter(FILTERS[key]).length;
  const covered = rows.filter((row) => !short(row) && !bare(row));
  const coveredPct = tally(coverage).covered;
  const hitRules = rows.reduce(
    (sum, row) => sum + row.rules.filter((rule) => rule.state === "hit").length,
    0,
  );
  const reviewRules = rows.reduce(
    (sum, row) => sum + row.rules.filter(flagged).length,
    0,
  );
  const need = rows.filter(short);

  const pick = (key: Filter) =>
    setFilter((now) => (now === key && key !== "all" ? "all" : key));
  const tile = (
    key: Exclude<Filter, "all">,
    value: number,
    note: string,
    tone: "warn" | "down" | null,
  ) => (
    <Kpi
      label={t(`journal.cov_${key}`)}
      value={value}
      valueTone={value && tone ? tone : undefined}
      note={note}
      pressed={filter === key}
      onPress={() => pick(key)}
    />
  );

  const segments = BAR.map((status) => ({
    status,
    rows: rows.filter((row) => row.status === status && row.weight),
  })).filter((seg) => seg.rows.length);
  const status = (key: Status) => t(`journal.cov_status_${key}`);
  const shown = filter === "all" ? rows : rows.filter(FILTERS[filter]);

  return (
    <div className="pr-cardbody jc-board">
      <div role="group" aria-label={t("journal.cov_filter_group")}>
        <KpiGrid>
          <Kpi
            label={t("journal.cov_covered")}
            value={`${coveredPct} %`}
            valueTone={coveredPct < 80 ? "warn" : "up"}
            note={t("journal.cov_covered_note", {
              n: covered.length,
              total: rows.length,
            })}
          />
          {tile("hit", hitRules, t("journal.cov_hit_note"), "warn")}
          {tile(
            "none",
            count("none"),
            t("journal.cov_none_note", {
              pct: pct(weightOf(rows.filter(FILTERS.none))),
            }),
            "down",
          )}
          {tile("gap", count("gap"), t("journal.cov_gap_note"), "down")}
          {tile(
            "review",
            reviewRules,
            t("journal.cov_review_note", { n: count("review"), total: rows.length }),
            "warn",
          )}
          {tile(
            "no_buy",
            count("no_buy"),
            t("journal.cov_no_buy_note", { total: rows.length }),
            null,
          )}
        </KpiGrid>
      </div>
      <p className="ag-sr">{t("journal.cov_covered_help")}</p>

      {segments.length ? (
        <>
          <div
            className="jc-bar"
            role="img"
            aria-label={segments
              .map((seg) => `${status(seg.status)} ${pct(weightOf(seg.rows))} %`)
              .join(", ")}
          >
            {segments.flatMap((seg) =>
              seg.rows.map((row) => (
                <i
                  key={row.ticker}
                  data-status={seg.status}
                  style={{ flexGrow: row.weight ?? 0 }}
                />
              )),
            )}
          </div>
          <ul className="jc-legend" aria-hidden="true">
            {segments.map((seg) => (
              <li key={seg.status} data-status={seg.status}>
                {status(seg.status)} <b>{pct(weightOf(seg.rows))} %</b>
              </li>
            ))}
          </ul>
        </>
      ) : null}

      {heaviest ? (
        <div className="jc-next">
          <p>
            <Inline
              text={t("journal.cov_next_note", {
                n: need.length,
                pct: pct(weightOf(need)),
              })}
            />
          </p>
          <button
            type="button"
            className="pr-btn pr-btn-p jc-cta"
            onClick={() =>
              askAssistant(
                t(draftKey(heaviest), {
                  ticker: rulesSubject(heaviest.ticker, profile?.name ?? ""),
                }),
                { topic: tickerTopic(heaviest.ticker) },
              )
            }
          >
            <Glyph name="spark" size={14} />
            {t("journal.cov_next", { ticker: heaviest.ticker })}
          </button>
        </div>
      ) : null}

      <RetireNotes {...notes} />

      <div className="jc-head">
        <p className="pr-hint" aria-live="polite">
          {filter === "all"
            ? t("journal.cov_count", { n: rows.length })
            : t("journal.cov_count_filtered", {
                filter: t(`journal.cov_${filter}`),
                n: shown.length,
                total: rows.length,
              })}
        </p>
        {filter === "all" ? null : (
          <button type="button" className="jc-link" onClick={() => setFilter("all")}>
            {t("journal.cov_show_all")}
          </button>
        )}
      </div>

      <ul className="jc-list">
        <li className="jc-cols" aria-hidden="true">
          <span>{t("journal.cov_col_name")}</span>
          <span>{t("journal.cov_col_weight")}</span>
          {FAMILIES.map((family) => (
            <span key={family}>{t(`journal.cov_fam_${family}`)}</span>
          ))}
          <span>{t("journal.cov_col_status")}</span>
        </li>
        {shown.map((row) => (
          <Holding
            key={row.ticker}
            row={row}
            open={open === row.ticker}
            onToggle={() => setOpen((now) => (now === row.ticker ? null : row.ticker))}
            onRetire={(rule) => retire(rule.id, ruleWords(t, rule, lang))}
          />
        ))}
      </ul>
    </div>
  );
}

/** One family's cell: what its kind asks of it and how its rules read. */
function Cell({ row, family }: { row: CoverageRow; family: Family }) {
  const t = useT();
  const label = t(`journal.cov_fam_${family}`);
  const own = row.rules.filter((rule) => rule.family === family);
  const [kind, text]: [string, ReactNode] = !row.applies.includes(family)
    ? ["na", t("journal.cov_cell_na")]
    : !own.length
      ? row.missing.includes(family)
        ? ["miss", t("journal.cov_cell_missing")]
        : [
            "off",
            <span key="off" title={t("journal.cov_cell_none")}>
              —
            </span>,
          ]
      : own.some((rule) => rule.state === "hit")
        ? ["hit", t("journal.cov_cell_hit")]
        : own.some(flagged)
          ? ["review", t("journal.cov_cell_review")]
          : [
              "ok",
              <>
                <Glyph name="check" size={12} />
                <span className="ag-sr">{t("journal.cov_cell_ok")}</span>
                {own.length > 1 ? own.length : null}
              </>,
            ];
  return (
    <span className="jc-cell" data-cell={kind}>
      <i>{label}</i>
      <b>{text}</b>
    </span>
  );
}

export function Holding({
  row,
  open,
  onToggle,
  onRetire,
}: {
  row: CoverageRow;
  open: boolean;
  onToggle: () => void;
  onRetire: (rule: CoverageRule) => void;
}) {
  const t = useT();
  const lang = useLang();
  const profile = useTickerProfile(row.ticker);
  const famWord = (family: Family) =>
    t(`journal.cov_fam_${family}`).toLocaleLowerCase();
  const label =
    row.status === "gap"
      ? t("journal.cov_lacks", { what: listed(t, row.missing.map(famWord)) })
      : t(`journal.cov_status_${row.status}`);
  const share =
    row.weight === null
      ? "—"
      : row.weight > 0 && row.weight < 0.0005
        ? `< ${formatter(lang, { maximumFractionDigits: 1 }).format(0.1)}`
        : formatter(lang, { maximumFractionDigits: 1 }).format(row.weight * 100);
  const weight = row.weight === null ? share : `${share} %`;
  const detail = `jc-d-${row.ticker}`;

  return (
    <li className="jc-row" data-status={row.status} data-open={open || undefined}>
      <TickerCell ticker={row.ticker} className="jc-tick" name={false}>
        <span className="ag-tick-sym">{profile?.symbol || row.ticker}</span>
        {profile?.name && profile.name.toUpperCase() !== row.ticker.toUpperCase() ? (
          <span className="ag-tick-name">{profile.name}</span>
        ) : null}
      </TickerCell>
      <span className="jc-weight">{weight}</span>
      <span className="jc-cells">
        {FAMILIES.map((family) => (
          <Cell key={family} row={row} family={family} />
        ))}
      </span>
      <button
        type="button"
        className="jc-toggle"
        aria-expanded={open}
        aria-controls={open ? detail : undefined}
        aria-label={t("journal.cov_toggle", { ticker: row.ticker, status: label })}
        onClick={onToggle}
      >
        <span className="jc-status" data-status={row.status}>
          {label}
        </span>
        <Glyph name="down" size={16} />
      </button>
      {open ? (
        <HoldingDetail
          id={detail}
          row={row}
          subject={rulesSubject(row.ticker, profile?.name ?? "")}
          share={share}
          onRetire={onRetire}
        />
      ) : null}
    </li>
  );
}

/**
 * An open holding: first each met rule as a decision to take, then what its
 * exit rules still lack, then its rules to sell and to add side by side, each
 * read against today (the live quote, fetched on open) with a track to its
 * line, and the buy checklist under the rules to add.
 */
function HoldingDetail({
  id,
  row,
  subject,
  share,
  onRetire,
}: {
  id: string;
  row: CoverageRow;
  subject: string;
  /** The holding's weight, formatted, for the cap flag. */
  share: string;
  onRetire: (rule: CoverageRule) => void;
}) {
  const t = useT();
  const lang = useLang();
  const base = useCurrency();
  const [menu, setMenu] = useState<string | null>(null);
  const quote = useApi(() => getQuote(row.ticker, base), [row.ticker, base]);
  const fit = useApi(
    () => (row.kind === "stock" ? getEntryFit(row.ticker) : Promise.resolve(null)),
    [row.ticker, row.kind],
  );
  const ask = (text: string) => askAssistant(text, { topic: tickerTopic(row.ticker) });
  const retire = (rule: CoverageRule) => {
    setMenu(null);
    onRetire(rule);
  };

  const live = quote.state === "loaded" ? quote.data : null;
  const ruleQuote: RuleQuote = {
    price: live?.price ?? null,
    high: live?.high_52w ?? null,
    weight: row.weight === null ? null : row.weight * 100,
  };
  const read = (entry: JournalEntry) =>
    readRule(entry, ruleQuote, entry.ticker.toUpperCase() === row.ticker.toUpperCase());
  const lines =
    fit.state === "loaded" && fit.data ? checklistLines(fit.data, t, lang) : null;

  const hits = row.rules.filter((rule) => rule.state === "hit");
  const exits = row.rules.filter(
    (rule) => rule.side === "exit" && rule.state !== "hit",
  );
  const buys = row.rules.filter((rule) => rule.side === "buy" && rule.state !== "hit");
  const fam = (family: Family) => t(`journal.cov_fam_${family}`);

  const flagText = (rule: CoverageRule) => {
    if (rule.flag === "drift") return t("journal.cov_flag_drift");
    if (rule.flag === "cap") return t("journal.cov_flag_cap", { weight: share });
    if (rule.flag === "old") {
      const days = (Date.now() - Date.parse(rule.since)) / DAY_MS;
      return t("journal.cov_flag_old", { n: Math.max(1, Math.round(days / 30)) });
    }
    return "";
  };

  const decision = (rule: CoverageRule) => {
    const words = ruleWords(t, rule, lang);
    const said =
      rule.family === "thesis" || rule.family === "event"
        ? t("journal.cov_rule_maybe")
        : t("journal.cov_rule_hit");
    const eyebrow = [
      fam(rule.family),
      said.toLocaleLowerCase(),
      rule.source_day ? calendarDay(rule.source_day, lang) : "",
    ]
      .filter(Boolean)
      .join(" · ");
    const cite = [
      rule.source,
      rule.source_day ? calendarDay(rule.source_day, lang) : "",
    ]
      .filter(Boolean)
      .join(" · ");
    return (
      <section key={rule.id} className="jc-x-dec" aria-labelledby={`${id}-${rule.id}`}>
        <p className="jc-x-eye">
          <span className="jc-status" data-status="hit">
            {t("journal.cov_status_hit")}
          </span>
          <span>{eyebrow}</span>
        </p>
        <h4 id={`${id}-${rule.id}`} className="jc-x-title">
          {words}
        </h4>
        {/* A one-pillar thesis already names it in its words. */}
        {rule.pillar && !words.includes(rule.pillar) ? (
          <p className="jc-x-pillar">
            {t("journal.pillar_hit", { pillar: rule.pillar })}
          </p>
        ) : null}
        {rule.quote ? (
          <blockquote className="jc-x-quote">
            <q>{rule.quote}</q>
            {cite ? <cite>{cite}</cite> : null}
          </blockquote>
        ) : null}
        <div className="jc-x-acts">
          <Link page="review" className="ag-jr-btn ag-jr-btn-accent">
            {rule.side === "buy" ? t("journal.cov_add") : t("journal.cov_sell")}
          </Link>
          <button
            type="button"
            className="ag-jr-btn"
            onClick={() =>
              ask(t("journal.rule_prompt", { ticker: subject, rule: words, now: said }))
            }
          >
            <Glyph name="spark" size={14} />
            {t("journal.cov_rewrite")}
          </button>
          <button
            type="button"
            className="ag-jr-btn"
            aria-label={`${t("journal.criteria_retire")}: ${words}`}
            onClick={() => retire(rule)}
          >
            {t("journal.cov_x_retire")}
          </button>
        </div>
      </section>
    );
  };

  const ruleRow = (entry: JournalEntry) => {
    const rule = row.rules.find((one) => one.id === entry.id);
    const flag = rule && flagged(rule) ? flagText(rule) : "";
    const words = rule ? ruleWords(t, rule, lang) : "";
    return (
      <RuleRow
        key={entry.id}
        rule={entry}
        reading={read(entry)}
        subject={subject}
        menu={menu === entry.id}
        onMenu={() => setMenu((now) => (now === entry.id ? null : entry.id))}
        onAsk={ask}
        onRetire={() => rule && retire(rule)}
        written={t("journal.cov_since", { day: calendarDay(entry.day, lang) })}
        chip={
          flag ? { kind: "review", label: t("journal.cov_rule_review") } : undefined
        }
        note={
          flag ? (
            <>
              <span className="jc-flag">{flag}</span>
              <button
                type="button"
                className="ag-jr-btn ag-jr-btn-accent"
                onClick={() =>
                  ask(
                    t("journal.rule_prompt", {
                      ticker: subject,
                      rule: words,
                      now: flag,
                    }),
                  )
                }
              >
                <Glyph name="spark" size={14} />
                {rule?.flag === "old"
                  ? t("journal.cov_recheck")
                  : t("journal.cov_adjust")}
              </button>
            </>
          ) : undefined
        }
      />
    );
  };
  // Price rules read "not read" until the quote is in: hold the lists a beat.
  const rules = (some: CoverageRule[]) =>
    quote.state === "loading" ? (
      <Skeleton rows={Math.min(some.length, 3)} />
    ) : (
      ruleGroups(t, some.map(asEntry), read, ruleRow)
    );
  const draft = (text: string, key: string) => (
    <div className="jc-x-later">
      <p>{text}</p>
      <button
        type="button"
        className="ag-jr-propose"
        onClick={() => ask(t(key, { ticker: subject }))}
      >
        <Glyph name="spark" size={14} />
        {t("journal.cov_draft")}
      </button>
    </div>
  );

  return (
    <div id={id} className="jc-detail">
      {hits.map(decision)}
      {!bare(row) && row.missing.length ? (
        <div className="jc-want">
          <p>
            {t("journal.cov_want", {
              what: listed(
                t,
                row.missing.map((family) => t(`journal.cov_want_${family}`)),
              ),
            })}
          </p>
          <button
            type="button"
            className="pr-btn pr-btn-p jc-cta"
            onClick={() => ask(t(draftKey(row), { ticker: subject }))}
          >
            <Glyph name="spark" size={14} />
            {t("journal.cov_draft")}
          </button>
        </div>
      ) : null}
      <div className="jc-x-cols">
        <section className="jc-x-sec" aria-labelledby={`${id}-exit`}>
          <h4 id={`${id}-exit`} className="jc-x-h">
            {t("journal.cov_x_exit")}
          </h4>
          {bare(row) ? (
            draft(t("journal.criteria_empty"), "journal.criteria_prompt")
          ) : exits.length ? (
            rules(exits)
          ) : (
            <p className="jc-x-none">{t("journal.cov_x_only_hit")}</p>
          )}
        </section>
        <section className="jc-x-sec jc-x-buy" aria-labelledby={`${id}-buy`}>
          <h4 id={`${id}-buy`} className="jc-x-h">
            {t("journal.cov_x_buy")}
          </h4>
          {buys.length ? (
            rules(buys)
          ) : hits.some((rule) => rule.side === "buy") ? (
            <p className="jc-x-none">{t("journal.cov_x_only_hit")}</p>
          ) : (
            draft(t("journal.cov_x_no_buy"), "journal.entry_prompt")
          )}
          {lines?.length ? <Checklist lines={lines} /> : null}
        </section>
      </div>
      <p className="jc-foot">
        {row.retired ? (
          <span>{t("journal.cov_retired", { n: row.retired })}</span>
        ) : null}
        <button
          type="button"
          className="jc-link"
          onClick={() => ask(t("journal.criteria_prompt", { ticker: subject }))}
        >
          {t("journal.cov_add_rule")}
        </button>
      </p>
    </div>
  );
}
