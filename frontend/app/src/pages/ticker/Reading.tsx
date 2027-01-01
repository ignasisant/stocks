/**
 * The read, at the top of a company's page: one tile per question a reader
 * brings to it — is the business any good, is the price, which way is it
 * going, what do the analysts and the insiders say, and when is the next
 * report. Each tile is a glyph, the question, the answer in a word or a
 * figure, and one short line of context; its tone colours the glyph and the
 * top edge, and it links to the card that answers it in full. Under them, the
 * Review page's verdict on it as a buy.
 *
 * No judgement is made here. Every tone is the one its own card already
 * draws: the moat's band, the P/E against its five years and the trend
 * (`Price.tsx` `cell`), the street's mean rating (`Analysts.tsx`). A tile
 * whose card has not answered yet says so rather than guessing.
 */

import { DASH, isNum, percent } from "../../shell/format";
import { useT } from "../../shell/i18n";
import { Pending } from "../../shell/Layout";
import { ratingLabel, ratingTone } from "./Analysts";
import { cell, isoToday } from "./Price";
import { jumpTo, sectionId, type SectionKey } from "./SectionTabs";
import { Judged } from "./Sections";
import { insiderSignal } from "./format";
import { Card } from "./ui";
import type {
  Analysts,
  EarningsEvent,
  Insiders,
  Metrics,
  Moat,
  Quote,
  Trend,
  Valuation,
} from "./types";

/** A tile whose feed has not answered: drawn as a bar, never as text. */
const PENDING = "\u0000pending";

/** undefined: not answered yet; null: the feed has nothing. */
type Maybe<T> = T | null | undefined;

type Glyph = "shield" | "tag" | "trend" | "bars" | "person" | "calendar";

type Signal = {
  key: string;
  label: string;
  /** The answer, in a word or a figure. */
  value: string;
  /** One short line of context under it; empty drops out. */
  sub: string;
  glyph: Glyph;
  /** up | down | warn | flat — the `ag-tone-*` ink of the glyph. */
  tone: string;
  to: SectionKey;
};

/** A catalogue word in lower case ("amplio") as a tile's headline. */
const capital = (word: string) => word.charAt(0).toLocaleUpperCase() + word.slice(1);

/** The cards' own tone words, on the app's four inks. */
function ink(tone: string | null | undefined): string {
  if (tone === "green" || tone === "up") return "up";
  if (tone === "red" || tone === "down") return "down";
  if (tone === "orange" || tone === "warn") return "warn";
  return "flat";
}

/** 16px line glyphs, drawn in the tile's ink. Decorative: the label says it. */
const GLYPH: Record<Glyph, string[]> = {
  shield: ["M12 3l7 3v5c0 4.5-3 8-7 10-4-2-7-5.5-7-10V6l7-3z"],
  tag: ["M3 12V4h8l10 10-8 8L3 12z", "M7.5 7.5h.01"],
  trend: ["M3 17l6-6 4 4 8-8", "M15 7h6v6"],
  bars: ["M5 20V12", "M12 20V5", "M19 20v-6"],
  person: ["M12 12a4 4 0 100-8 4 4 0 000 8z", "M4 21c0-4 3.6-6.5 8-6.5s8 2.5 8 6.5"],
  calendar: ["M3 6h18v14H3z", "M3 10h18", "M8 3v4", "M16 3v4"],
};

function Glyph({ name }: { name: Glyph }) {
  return (
    <svg
      className="ag-kpi-glyph"
      viewBox="0 0 24 24"
      width="16"
      height="16"
      fill="none"
      stroke="currentColor"
      strokeWidth="2"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
      focusable="false"
    >
      {GLYPH[name].map((d) => (
        <path key={d} d={d} />
      ))}
    </svg>
  );
}

/**
 * The one figure a folded card shows beside its title, for the cards whose
 * answer the reading above already holds — so no request is made for a card
 * the reader has not opened. Keyed by the card's fold id; a card with nothing
 * settled yet, or nothing to say, has no entry.
 */
export function readingFigures(
  t: ReturnType<typeof useT>,
  data: {
    trend: Trend | null;
    valuation: Valuation | null;
    events: EarningsEvent[];
    quote: Quote | null;
    moat: Maybe<Moat>;
    analysts: Maybe<Analysts>;
    insiders: Maybe<Insiders>;
  },
): Record<string, string> {
  const out: Record<string, string> = {};
  if (data.moat?.rating_key) out.moat = capital(t(data.moat.rating_key));
  const { analysts } = data;
  if (analysts?.covered) {
    const upside = isNum(analysts.targets?.upside_median)
      ? percent(analysts.targets.upside_median, {
          digits: 0,
          signed: "always",
          tight: true,
        })
      : null;
    out.analysts = [
      ratingLabel(t, analysts.rating),
      upside ? t("ticker.read_target", { pct: upside }) : "",
    ]
      .filter(Boolean)
      .join(" · ");
  }
  if (data.insiders !== undefined) {
    out.insiders = insiderText(t, data.insiders);
  }
  const pe = cell("pe", {
    bars: null,
    live: data.quote?.price ?? data.trend?.price ?? null,
    fund: null,
    stats: null,
    quote: data.quote,
    valuation: data.valuation,
    trend: data.trend,
    events: data.events,
    today: isoToday(),
    t,
  });
  if (pe.value !== DASH) out.valuation = `${pe.label} ${pe.value}`;
  return out;
}

export function ReadingSection({
  trend,
  valuation,
  events,
  quote,
  metrics,
  analysts,
  insiders,
  moat,
  waiting,
  judgedRoom = true,
}: {
  trend: Trend | null;
  valuation: Valuation | null;
  events: EarningsEvent[];
  quote: Quote | null;
  metrics: Maybe<Metrics>;
  analysts: Maybe<Analysts>;
  insiders: Maybe<Insiders>;
  moat: Maybe<Moat>;
  /** The feeds still on their way, whose tiles wait rather than drop out. */
  waiting?: { valuation: boolean; trend: boolean; events: boolean };
  /** Whether the verdict's room is held while its figures are on their way. */
  judgedRoom?: boolean;
}) {
  const t = useT();
  // A tile with nothing to say is not drawn, and three to a row on a phone
  // that is a row less: a feed that has not answered yet keeps its tile, or
  // the card shrinks by that row and grows it back when the answer lands.
  const awaited = (still: boolean | undefined, value: string) =>
    still && value === DASH ? PENDING : value;
  const shared = {
    bars: null,
    live: quote?.price ?? trend?.price ?? null,
    fund: null,
    stats: null,
    quote,
    valuation,
    trend,
    events,
    today: isoToday(),
    t,
  };
  const dash = (text: string) => (text === DASH ? "" : text);

  const pe = cell("pe", shared);
  const run = cell("trend", shared);
  const next = cell("next_results", shared);

  const upside =
    analysts?.covered && isNum(analysts.targets?.upside_median)
      ? (percent(analysts.targets.upside_median, {
          digits: 0,
          signed: "always",
          tight: true,
        }) ?? DASH)
      : null;

  const signals: Signal[] = [
    {
      key: "business",
      label: t("ticker.read_business"),
      value:
        moat === undefined
          ? PENDING
          : moat?.rating_key
            ? capital(t(moat.rating_key))
            : DASH,
      sub: "",
      glyph: "shield",
      tone: ink(moat?.rating_tone),
      to: "business",
    },
    {
      key: "price",
      label: pe.label,
      value: awaited(waiting?.valuation, pe.value),
      sub: dash(pe.note),
      glyph: "tag",
      tone: ink(pe.tone),
      to: "valuation",
    },
    {
      key: "trend",
      label: t("ticker.trend"),
      value: awaited(waiting?.trend, run.value),
      sub: dash(run.note),
      glyph: "trend",
      tone: ink(run.tone),
      to: "price",
    },
    {
      key: "analysts",
      label: t("ticker.read_analysts"),
      value:
        analysts === undefined
          ? PENDING
          : !analysts?.covered
            ? t("ticker.read_uncovered")
            : ratingLabel(t, analysts.rating),
      sub: upside ? t("ticker.read_target", { pct: upside }) : "",
      glyph: "bars",
      tone:
        analysts?.covered && isNum(analysts.rating_mean)
          ? ratingTone(analysts.rating_mean)
          : "flat",
      to: "opinions",
    },
    {
      key: "insiders",
      label: t("ticker.read_insiders"),
      value: insiderText(t, insiders),
      sub: "",
      glyph: "person",
      // Only buying reads as a signal: insiders sell for a hundred reasons
      // (taxes, a house, a vesting schedule) and buy for one. A cluster of
      // routine buyers is a calendar, not a view.
      tone: ["cluster", "deliberate"].includes(
        insiderSignal(insiders?.summary ?? null) ?? "",
      )
        ? "up"
        : "flat",
      to: "opinions",
    },
    {
      key: "calendar",
      label: next.label,
      value: awaited(waiting?.events, next.value),
      sub: dash(next.note),
      glyph: "calendar",
      tone: "flat",
      to: "price",
    },
  ];

  // A signal with nothing to say ("Business —", a settled answer with no moat
  // rated) is not drawn: an empty tile in the page's first screen reads as a
  // gap, and the rest of the row is the reading.
  const drawn = signals.filter((one) => !(one.value === DASH && !one.sub));

  const judged = metrics?.judged;
  return (
    <Card title={t("ticker.reading")}>
      <ul className="tk-signals">
        {drawn.map((one) => (
          <li key={one.key}>
            <a
              className={`ag-kpi-link ag-tone-${one.tone}`}
              href={`#${sectionId(one.to)}`}
              onClick={(event) => {
                event.preventDefault();
                jumpTo(one.to);
              }}
            >
              <span className="ag-kpi-link-head">
                <Glyph name={one.glyph} />
                <span className="ag-kpi-link-label">{one.label}</span>
              </span>
              <span className="ag-kpi-link-value">
                {one.value === PENDING ? <Pending /> : one.value}
              </span>
              {one.sub ? <span className="ag-kpi-link-sub">{one.sub}</span> : null}
            </a>
          </li>
        ))}
      </ul>
      {metrics && judged && judged.verdict !== "unrated" ? (
        <Judged ticker={metrics.ticker} judged={judged} cautions={metrics.cautions} />
      ) : metrics === undefined && judgedRoom ? (
        <JudgedWait />
      ) : null}
    </Card>
  );
}

/**
 * The verdict's room while its figures are on their way. It lands under the
 * tiles, above the price card, and a card the reader is already on would be
 * pushed down the page by it — on arrival, at the top, where nothing can
 * scroll to make up for it (`shell/keepPlace`).
 */
export function JudgedWait() {
  return (
    <div className="tk-judged tk-judged-wait" aria-hidden="true">
      <span className="ag-skeleton-row" />
    </div>
  );
}

function insiderText(t: ReturnType<typeof useT>, insiders: Maybe<Insiders>): string {
  if (insiders === undefined) return PENDING;
  const summary = insiders?.summary;
  if (!insiders?.source || !summary)
    return t(
      insiders?.foreign_issuer
        ? "ticker.read_insiders_foreign"
        : "ticker.read_insiders_none",
    );
  const signal = insiderSignal(summary);
  if (signal === "cluster")
    return t("ticker.read_insiders_cluster", { n: summary.buyers });
  if (signal === "deliberate")
    return t("ticker.read_insiders_deliberate", { n: summary.deliberate_buyers ?? 0 });
  if (signal === "routine") return t("ticker.read_insiders_routine");
  if (summary.buy_count === 0 && summary.sell_count === 0) {
    return t(
      summary.planned_sell_count
        ? "ticker.read_insiders_planned"
        : "ticker.read_insiders_quiet",
    );
  }
  return summary.net_value > 0
    ? t("ticker.read_insiders_buying")
    : t("ticker.read_insiders_selling");
}
