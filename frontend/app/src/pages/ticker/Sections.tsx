/**
 * The page's tabular sections: KPIs, moat, insider dealing, fund basket, comps.
 *
 * One rule runs through all of them, and it is the project's rather than a
 * React one: a figure the server could not compute renders as an em dash, and a
 * source that does not cover the name says so in words. Neither ever renders as
 * a zero, because "nothing happened" and "nobody publishes this" look identical
 * once you print them both as 0.
 */

import { useId, useState, type ReactNode } from "react";
import { known, useLang, useT } from "../../shell/i18n";
import { TickerCell } from "../../shell/tickers";
import { InsiderFlow, FundExposure } from "./Charts";
import {
  currencySymbol,
  insiderPrice,
  insiderSignal,
  insiderValue,
  kpiText,
  orElse,
  type Translate,
} from "./format";
import { Banner, Bold, Card, Note, Scroll, useMobile } from "./ui";
import { Chip, Help, Kpi, KpiGrid, bandTone } from "../../ui/Kpi";
import type {
  ClosedEnd,
  Comparables,
  FigureSource,
  Fund,
  FundWrapper,
  Insiders,
  Kpi as KpiRow,
  Metrics,
  Moat,
  MoatPillar,
  Shorts,
  SourceCheck,
  SourcedFigure,
  TickerJudged,
} from "./types";
import { num } from "../../shell/numbers";
import { Link } from "../../shell/router";
import { useApi } from "../../shell/useApi";
import { getEntryFit } from "./data";
import { entryFigure, entryText } from "../../ui/holdingReads";
import { score, verdictTone } from "../review/format";
import { useHelp } from "../review/lines";
import { calendarDay } from "../../shell/dates";
import { DASH, compact, decimal, price as money, percent } from "../../shell/format";

// ------------------------------------------------------------------ KPI grid

/**
 * The muted line under a tile: the rivals' median, and on the P/E the figure
 * at a normal year's margin when this one is a cycle's peak. The P25–P75
 * rides the title; the median is what a glance needs.
 */
function KpiNote({
  kpi,
  normalPe,
  reportedPe,
}: {
  kpi: KpiRow;
  normalPe: number | null;
  reportedPe: number | null;
}) {
  const t = useT();
  const pe = kpi.key === "pe_ttm";
  const normal =
    pe && normalPe !== null
      ? t("ticker.kpi_normal_pe", { value: kpiText(normalPe, "x") })
      : pe && reportedPe !== null
        ? t("ticker.kpi_pe_one_offs", { value: kpiText(reportedPe, "x") })
        : null;
  const band = kpi.peer_band;
  const peers = band
    ? t("ticker.kpi_peer_median", { value: kpiText(band[1], kpi.unit) })
    : null;
  if (!normal && !peers) return null;
  return (
    <span
      title={
        band
          ? t("ticker.kpi_peer_range", {
              low: kpiText(band[0], kpi.unit),
              high: kpiText(band[2], kpi.unit),
            })
          : undefined
      }
    >
      {[normal, peers].filter(Boolean).join(" · ")}
    </span>
  );
}

/**
 * What the review engine would hold against this company, named on its page:
 * the same codes and the same strings, so a warning reads alike wherever it
 * shows. Amber, because each one is a reason to look, not a verdict.
 */
function Cautions({ codes }: { codes: string[] }) {
  const t = useT();
  if (codes.length === 0) return null;
  return (
    <div className="tk-watch" role="group" aria-label={t("ticker.watch_title")}>
      <span className="tk-watch-title">{t("ticker.watch_title")}</span>
      {codes.map((code) => (
        <span key={code} className="tk-watch-item">
          <Chip chip={{ text: t(`review.reason_${code}`), tone: "warn" }} />
          <Help text={t(`review.reason_${code}_help`)} />
        </span>
      ))}
    </div>
  );
}

/**
 * The Review page's verdict on this company read as a new buy: the same
 * chip, scores and reasons as its outside rows. A held name's own verdict
 * hangs on its weight, which only the Review page draws, so the link goes
 * there. The warnings are left to `Cautions` below, not said twice.
 */
/** A 0–100 score as a bar with its name beside it; the figure is the text. */
function Meter({ label, raw, shown }: { label: string; raw: number; shown: string }) {
  const width = Math.max(0, Math.min(100, raw));
  return (
    <span className="tk-score">
      <span className="tk-score-name">{label}</span>
      <span className="tk-score-bar" aria-hidden="true">
        <span className="tk-score-fill" style={{ width: `${width}%` }} />
      </span>
      <span className="tk-score-value">{shown}</span>
    </span>
  );
}

export function Judged({
  ticker,
  judged,
  cautions,
}: {
  ticker: string;
  judged: TickerJudged;
  cautions: string[];
}) {
  const t = useT();
  const help = useHelp();
  const quality = score(judged.quality);
  const cheapness = score(judged.cheapness);
  const shown = new Set(cautions);
  const implied = percent(judged.implied_growth ?? null, {
    digits: 1,
    tight: true,
    signed: true,
  });
  const past = percent(judged.past_growth ?? null, {
    digits: 1,
    tight: true,
    signed: true,
  });
  // The line says it with the figures; the reason would only repeat it.
  const feared = judged.reasons.includes("priced_for_decline");
  if (implied !== null && feared) shown.add("priced_for_decline");
  const reasons = judged.reasons.filter((code) => !shown.has(code)).slice(0, 3);
  return (
    <div className="tk-judged" role="group" aria-label={t("ticker.judged_title")}>
      <div className="tk-judged-head">
        <span className="tk-judged-title">{t("ticker.judged_title")}</span>
        <span className="tk-watch-item">
          <Chip
            chip={{
              text: t(`review.verdict_${judged.verdict}`),
              tone: verdictTone(judged.verdict),
            }}
          />
          <Help text={help(`review.verdict_${judged.verdict}_help`)} />
        </span>
        {quality !== null && cheapness !== null ? (
          <span className="tk-judged-meters">
            <Meter
              label={t("ticker.judged_quality")}
              raw={judged.quality ?? 0}
              shown={quality}
            />
            <Meter
              label={t("ticker.judged_price")}
              raw={judged.cheapness ?? 0}
              shown={cheapness}
            />
          </span>
        ) : null}
        <Link className="tk-judged-link" page="review" params={{ add: ticker }}>
          {t("ticker.judged_link")}
        </Link>
      </div>
      {implied !== null || reasons.length > 0 ? (
        <div className="tk-judged-foot">
          {implied !== null ? (
            <span className={feared ? "tk-pill is-warn" : "tk-pill"}>
              {t("ticker.judged_implied", { implied })}
              {past !== null ? ` · ${t("ticker.judged_past", { past })}` : null}
              <Help text={help("review.metric_implied_growth_help")} />
            </span>
          ) : null}
          {reasons.map((code) => (
            <span key={code} className="tk-pill">
              {t(`review.reason_${code}`)}
            </span>
          ))}
        </div>
      ) : null}
    </div>
  );
}

/**
 * The reader's own entry criteria on this name: how many it meets, and the
 * ones it breaks. "See" unfolds every line with the figure it was held to,
 * since a count alone does not say which ones passed. Nothing without a
 * checklist, or before it answers — a count is not worth a skeleton. A line
 * the feed could not read is neither met nor broken, so "3 of 5" can leave
 * one unsaid.
 */
function EntryFitLine({ ticker }: { ticker: string }) {
  const t = useT();
  const lang = useLang();
  const lines = useId();
  const [open, setOpen] = useState(false);
  const query = useApi(() => getEntryFit(ticker), [ticker]);
  if (query.state !== "loaded" || !query.data.set || !query.data.total) return null;
  const fit = query.data;
  const broken = fit.lines.filter((line) => line.state === "fail");
  const tone = fit.failed ? "warn" : fit.met === fit.total ? "up" : "flat";
  return (
    <div className="tk-entry" role="group" aria-label={t("ticker.entry_title")}>
      <button
        type="button"
        className="tk-entry-head"
        aria-expanded={open}
        aria-controls={lines}
        onClick={() => setOpen((was) => !was)}
      >
        <span className="tk-watch-title">{t("ticker.entry_title")}</span>
        <Chip
          chip={{
            text: t("ticker.entry_met", { met: fit.met, total: fit.total }),
            tone,
          }}
        />
        <span className="tk-entry-hint">
          {open ? t("ticker.entry_hide") : t("ticker.entry_show")}
        </span>
      </button>
      {open ? (
        <div id={lines}>
          <ul className="tk-entry-lines">
            {fit.lines.map((line) => (
              <li className={`tk-entry-line tk-entry-${line.state}`} key={line.rule}>
                <span className="tk-entry-mark" aria-hidden="true">
                  {line.state === "pass" ? "✓" : line.state === "fail" ? "✗" : "–"}
                </span>
                <span className="tk-entry-rule">
                  <span className="ag-sr">
                    {t(`ticker.entry_state_${line.state}`)}{" "}
                  </span>
                  {entryText(line, t, lang)}
                  {line.basis === "ex_goodwill" ? (
                    <span className="tk-entry-note">
                      {t("ticker.entry_ex_goodwill")}
                    </span>
                  ) : null}
                </span>
                <span className="tk-entry-value">
                  {line.value === null
                    ? t("ticker.entry_no_value")
                    : entryFigure(line.rule, line.value, lang)}
                </span>
              </li>
            ))}
          </ul>
          <Link className="tk-entry-edit" page="plan" params={{ tab: "rules" }}>
            {t("ticker.entry_link")}
          </Link>
        </div>
      ) : broken.length > 0 ? (
        <p className="tk-judged-why">
          {t("review.entry_breaks", {
            lines: broken.map((line) => entryText(line, t, lang)).join(" · "),
          })}
        </p>
      ) : null}
    </div>
  );
}

export function MetricsSection({ metrics }: { metrics: Metrics }) {
  const t = useT();
  const byKey = new Map(metrics.kpis.map((kpi) => [kpi.key, kpi]));

  // Every figure null means the source answered with nothing — a throttled
  // Yahoo, a symbol it does not cover. Said in words, because nine "n/a" tiles
  // look like nine separate gaps rather than one failed fetch.
  if (metrics.grid.length === 0 || metrics.kpis.every((kpi) => kpi.value === null)) {
    return (
      <Card fold="fundamentals" title={t("ticker.fundamentals")}>
        <Note>{t("ticker.fundamentals_failed")}</Note>
      </Card>
    );
  }

  // A dollar company, a base asked for, and no converted figure back: the FX
  // endpoint could not answer. Different from "nothing to convert".
  const fxFailed =
    metrics.base !== null &&
    metrics.currency === "USD" &&
    metrics.base !== "USD" &&
    byKey.get("market_cap")?.value !== null &&
    byKey.get("market_cap")?.value !== undefined &&
    metrics.market_cap_base === null;

  return (
    <Card fold="fundamentals" title={t("ticker.fundamentals")}>
      <EntryFitLine ticker={metrics.ticker} />
      <KpiGrid>
        {/* The tiles the server says this grid has, in its order, and every one
            of them drawn: a missing figure prints "n/a" rather than vanishing,
            because a grid that changes shape per company cannot be read at a
            glance. */}
        {metrics.grid.map((tile) => {
          const kpi = byKey.get(tile.key);
          if (!kpi) return null;
          // The label is a KEY the API names and a string this page owns; the
          // English one the API also carries is the fallback, never the first
          // choice, or a Spanish reader gets "Net debt/EBITDA".
          const label = orElse(t, tile.label_key, kpi.label);
          const help = orElse(t, tile.help_key ?? `kpi.${tile.key}.desc`, kpi.desc);
          return (
            <Kpi
              key={tile.key}
              label={label}
              help={help || undefined}
              value={kpiText(kpi.value, kpi.unit)}
              note={
                <KpiNote
                  kpi={kpi}
                  normalPe={metrics.normal_pe}
                  reportedPe={metrics.reported_pe ?? null}
                />
              }
              // Coloured by the tone the domain's band carries, never by the
              // label: the labels grow ("net cash", "heavy dilution") and a
              // client matching on them shows each new one as neutral.
              chip={
                kpi.verdict
                  ? {
                      text: orElse(
                        t,
                        `ticker.verdict_${kpi.verdict.replace(/ /g, "_")}`,
                        kpi.verdict,
                      ),
                      tone: bandTone(kpi.verdict_tone),
                    }
                  : null
              }
            />
          );
        })}
      </KpiGrid>
      <Cautions codes={metrics.cautions} />
      {metrics.peers ? (
        <Note>
          {t("ticker.kpi_peers_from", {
            n: metrics.peers.count,
            name:
              metrics.peers.kind === "sector"
                ? orElse(
                    t,
                    `sentiment.sector_${metrics.peers.name.toLowerCase().replace(/ /g, "_")}`,
                    metrics.peers.name,
                  )
                : metrics.peers.name,
          })}
        </Note>
      ) : null}
      {fxFailed ? <Note>{t("ticker.fx_unavailable")}</Note> : null}
      {/* The one figure here that is the reader's rather than the company's: a
          dollar market cap restated in the money they keep their book in. */}
      {metrics.market_cap_base_formatted && metrics.base ? (
        <Note>
          {t("ticker.market_cap_fx", {
            usd: kpiText(byKey.get("market_cap")?.value ?? null, "money"),
            conv: kpiText(metrics.market_cap_base, "money"),
            ccy: metrics.base,
            rate: metrics.fx_rate === null ? DASH : num(metrics.fx_rate, 4),
            as_of: metrics.fx_as_of ? calendarDay(metrics.fx_as_of) : DASH,
          })}
        </Note>
      ) : null}
    </Card>
  );
}

// ---------------------------------------------------------------------- moat

export function MoatSection({ moat }: { moat: Moat }) {
  const t = useT();
  // Under three scored pillars there is no score, and the card says why rather
  // than disappearing: a company whose filings are too short to judge is a
  // finding, and a section that vanishes reads as one that failed to load.
  if (moat.score === null || moat.pillars.length === 0) {
    return (
      <Card fold="moat" title={t("ticker.moat")}>
        <Note>{t("ticker.moat_insufficient")}</Note>
      </Card>
    );
  }
  return (
    <Card
      fold="moat"
      title={t("ticker.moat")}
      note={t("ticker.moat_caption", { years: moat.years })}
    >
      {/* The score and its five pillars as six tiles of one grid: three a row
          on a desktop, two on a tablet, one on a phone — never one tile
          stretched across the page with five bars as long as the screen. */}
      <div className="tk-moat">
        <KpiGrid>
          {/* The band's tone from the server and the KPI's own description on
              the tooltip, which is where the reader learns ≥70 is "wide". */}
          <Kpi
            label={t("ticker.moat_score")}
            help={orElse(t, "kpi.moat.desc", "") || undefined}
            value={num(moat.score, 0)}
            chip={
              moat.rating
                ? {
                    text: moat.rating_key
                      ? orElse(t, moat.rating_key, moat.rating)
                      : moat.rating,
                    tone: bandTone(moat.rating_tone),
                  }
                : null
            }
          />
          {moat.pillars.map((pillar) => (
            <Kpi
              key={pillar.key}
              label={orElse(t, pillar.label_key, pillar.label)}
              value={pillar.score === null ? DASH : num(pillar.score, 0)}
              // How much of the score this pillar decides. Without it the five
              // read as equal, and they are not.
              chip={
                pillar.score === null
                  ? null
                  : {
                      text: t("ticker.weight", {
                        pct: percent(pillar.weight, { digits: 0, tight: true }) ?? DASH,
                      }),
                      tone: "flat",
                    }
              }
            >
              {/* An unscored pillar gets no bar rather than an empty one: a bar
                  at zero reads as a pillar that scored nothing. The bar sits
                  under the figure it draws, the sentence behind it last. */}
              {pillar.score === null ? null : (
                <div className="tk-bar" aria-hidden="true">
                  <div
                    className={`tk-bar-fill tk-bar-${bandTone(pillar.tone)}`}
                    style={{ width: `${pillar.score}%` }}
                  />
                </div>
              )}
              <span className="ag-kpi-note">{moatDetail(t, pillar)}</span>
            </Kpi>
          ))}
        </KpiGrid>
      </div>
    </Card>
  );
}

/** How each moat fact prints inside its sentence. */
const MOAT_FACTS: Record<string, (value: number) => string> = {
  roic: (value) => percent(value, { digits: 0, tight: true }) ?? DASH,
  margin: (value) => percent(value, { digits: 0, tight: true }) ?? DASH,
  cagr: (value) => percent(value, { digits: 0, tight: true }) ?? DASH,
  // Percentage points; the unit is the sentence's, since it is worded per
  // language ("pp", "p. p.").
  sd: (value) => num(value * 100, 1),
  change: (value) => {
    // Rounded first, so a drift too small to print reads +0.0, not -0.0.
    const points = Math.round(value * 1000) / 10 || 0;
    return `${points >= 0 ? "+" : ""}${num(points, 1)}`;
  },
  shares: (value) =>
    percent(value, { digits: 1, signed: "always", tight: true }) ?? DASH,
};

/** The pillar's detail in the reader's language, or the API's English. */
export function moatDetail(t: Translate, pillar: MoatPillar): string {
  const values = Object.fromEntries(
    Object.entries(pillar.facts).map(([name, value]) => [
      name,
      MOAT_FACTS[name]?.(value) ?? String(value),
    ]),
  );
  return known(t, pillar.detail_key) ? t(pillar.detail_key, values) : pillar.detail;
}

// -------------------------------------------------------------------- shorts

const pct2 = (value: number | null | undefined) =>
  typeof value === "number" ? `${num(value, 2)}%` : DASH;

/**
 * What is being bet against the company: a US name's short interest (and the
 * share of recent volume that was shorting), or a European name's disclosed net
 * short positions. Nothing to say, nothing drawn: a name no source covers must
 * not read as "nobody is short".
 */
export function ShortsSection({ shorts }: { shorts: Shorts }) {
  const t = useT();
  const { us, eu } = shorts;

  if (us) {
    return (
      <Card
        fold="shorts"
        title={t("ticker.shorts_title")}
        note={t("ticker.shorts_us_caption")}
      >
        <KpiGrid>
          <Kpi
            label={t("ticker.shorts_pct_float")}
            value={pct2(us.pct_float)}
            note={us.as_of ? calendarDay(us.as_of) : undefined}
            help={t("ticker.shorts_pct_float_help")}
          />
          <Kpi
            label={t("ticker.shorts_days_to_cover")}
            value={us.days_to_cover === null ? DASH : num(us.days_to_cover, 1)}
            help={t("ticker.shorts_days_to_cover_help")}
          />
          <Kpi
            label={t("ticker.shorts_vs_prior")}
            value={
              us.change_pct === null
                ? DASH
                : `${decimal(us.change_pct, { digits: 1, signed: "always" }) ?? DASH}%`
            }
          />
          {us.volume_ratio !== null ? (
            <Kpi
              label={t("ticker.shorts_volume", { days: us.volume_days ?? 0 })}
              value={`${num(us.volume_ratio, 1)}%`}
              help={t("ticker.shorts_volume_help")}
            />
          ) : null}
        </KpiGrid>
      </Card>
    );
  }

  if (!eu) return null;
  return (
    <Card
      fold="shorts"
      title={t("ticker.shorts_title")}
      note={t("ticker.shorts_eu_caption", { source: eu.source })}
    >
      <KpiGrid>
        <Kpi
          label={t("ticker.shorts_total")}
          value={pct2(eu.total_pct)}
          note={eu.as_of ? calendarDay(eu.as_of) : undefined}
          help={t("ticker.shorts_total_help")}
        />
        {eu.holders_count ? (
          <Kpi label={t("ticker.shorts_holders")} value={String(eu.holders_count)} />
        ) : null}
      </KpiGrid>
      {eu.holders.length ? (
        <Scroll>
          <table className="tk-table">
            <thead>
              <tr>
                <th>{t("ticker.shorts_col_holder")}</th>
                <th>{t("ticker.shorts_col_pct")}</th>
                <th>{t("ticker.col_date")}</th>
              </tr>
            </thead>
            <tbody>
              {eu.holders.map((holder) => (
                <tr key={`${holder.name}-${holder.date}`}>
                  <td>{holder.name}</td>
                  <td>{pct2(holder.pct)}</td>
                  <td>{holder.date ? calendarDay(holder.date) : DASH}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </Scroll>
      ) : (
        <Note>{t("ticker.shorts_no_holders", { source: eu.source })}</Note>
      )}
    </Card>
  );
}

// ------------------------------------------------------------------ insiders

export function InsidersSection({ insiders }: { insiders: Insiders }) {
  const t = useT();
  const mobile = useMobile();
  // The trades are the evidence behind the tiles and the chart, not the
  // reading itself: thirty rows of Form 4 lines push everything below the card
  // off screen, so they wait behind a button.
  const [showTrades, setShowTrades] = useState(false);
  const summary = insiders.summary;

  // No source is two different findings, worded differently: a US filer whose
  // insiders have not traded, or an issuer that files no Form 4 at all. Saying
  // nothing would read as neither.
  if (!insiders.source) {
    return (
      <Card fold="insiders" title={t("ticker.insider_activity")}>
        <Note>
          {t(
            insiders.sec_filer === false
              ? "ticker.no_form4_non_us"
              : insiders.foreign_issuer
                ? "ticker.no_form4_foreign"
                : "ticker.no_form4",
          )}
        </Note>
      </Card>
    );
  }

  const ccy = insiders.trades[0]?.currency ?? null;
  const rows = insiders.trades.slice(0, 30);
  const signal = insiderSignal(summary);

  return (
    <Card
      fold="insiders"
      title={t("ticker.insider_activity")}
      note={t(
        insiders.source === "BaFin"
          ? "ticker.insider_caption_bafin"
          : insiders.source === "CNMV"
            ? "ticker.insider_caption_cnmv"
            : "ticker.insider_caption",
      )}
    >
      {summary ? (
        <KpiGrid>
          {/* Counts on the value line, money on the chip. The count is how many
              trades, which is not how many people: those are the fourth tile,
              and swapping them overstates one insider trading five times. */}
          <Kpi
            label={t("ticker.buys_open_market")}
            value={String(summary.buy_count)}
            chip={
              summary.buy_value
                ? {
                    text: `+${compact(summary.buy_value, { prefix: currencySymbol(ccy ?? "USD"), digits: 1 }) ?? DASH}`,
                    tone: "up",
                  }
                : null
            }
          />
          <Kpi
            label={t("ticker.sells_open_market")}
            value={String(summary.sell_count)}
            chip={
              summary.sell_value
                ? {
                    text: `-${compact(summary.sell_value, { prefix: currencySymbol(ccy ?? "USD"), digits: 1 }) ?? DASH}`,
                    tone: "down",
                  }
                : null
            }
          />
          <Kpi
            label={t("ticker.net_window", { days: summary.window_days })}
            value={
              compact(summary.net_value, {
                prefix: currencySymbol(ccy ?? "USD"),
                digits: 1,
              }) ?? DASH
            }
          />
          <Kpi
            label={t("ticker.distinct_buyers_sellers")}
            value={`${summary.buyers} / ${summary.sellers}`}
          />
        </KpiGrid>
      ) : null}
      {/* What the sell tile leaves out, and what it may still hold by mistake:
          a planned sale is no view on the price, and the tile has to say it
          dropped one rather than look quieter than the filings. */}
      {summary?.planned_sell_count ? (
        <Note>
          {t("ticker.insider_planned_note", {
            n: summary.planned_sell_count,
            value:
              compact(summary.planned_sell_value ?? 0, {
                prefix: currencySymbol(ccy ?? "USD"),
                digits: 1,
              }) ?? DASH,
          })}
        </Note>
      ) : null}
      {summary?.unread_sell_count ? (
        <Note>{t("ticker.insider_unread_note", { n: summary.unread_sell_count })}</Note>
      ) : null}

      {/* The one reading the page offers on this data, in the app's words. */}
      {signal === "cluster" ? (
        <Banner tone="good">{t("ticker.cluster_buying")}</Banner>
      ) : signal === "deliberate" ? (
        <Banner tone="good">{t("ticker.insider_deliberate")}</Banner>
      ) : signal === "routine" ? (
        <Note>{t("ticker.insider_routine_only")}</Note>
      ) : signal === "selling" ? (
        <Banner tone="warn">{t("ticker.selling_dominates")}</Banner>
      ) : null}

      <InsiderFlow insiders={insiders} />

      {rows.length ? (
        <button
          type="button"
          className="ag-btn tk-show-more"
          aria-expanded={showTrades}
          onClick={() => setShowTrades((was) => !was)}
        >
          {showTrades
            ? t("ticker.insider_hide_trades")
            : t("ticker.insider_show_trades", { n: rows.length })}
        </button>
      ) : null}

      {!showTrades ? null : mobile ? (
        <div className="tk-stack">
          {rows.map((trade, index) => (
            <div
              className="tk-stack-card"
              key={`${trade.date}-${trade.insider}-${index}`}
            >
              <p className="tk-stack-title">{trade.insider}</p>
              <Line
                label={t("ticker.col_date")}
                value={trade.date ? calendarDay(trade.date) : DASH}
              />
              {/* The label is ours; the value is the filer's own words. */}
              <Line label={t("ticker.col_role")} value={trade.role} />
              {filedLate(trade) ? (
                <Line
                  label={t("ticker.insider_filed_label")}
                  value={calendarDay(trade.filed!)}
                />
              ) : null}
              <Line label={t("ticker.col_type")} value={codeLabel(t, trade)} />
              {buyReading(t, trade) ? (
                <Line
                  label={t("ticker.insider_reading")}
                  value={buyReading(t, trade)}
                />
              ) : null}
              <Line
                label={t("ticker.col_shares")}
                value={decimal(trade.shares, { digits: 0, signed: "always" }) ?? DASH}
                tone={trade.shares >= 0 ? "green" : "red"}
              />
              {trade.price !== null ? (
                <Line
                  label={t("ticker.col_price")}
                  value={insiderPrice(trade.price, trade.currency)}
                />
              ) : null}
              {trade.value !== null ? (
                <Line
                  label={t("ticker.col_value")}
                  value={insiderValue(trade.value, trade.currency)}
                  tone={trade.value >= 0 ? "green" : "red"}
                />
              ) : null}
            </div>
          ))}
        </div>
      ) : (
        <Scroll>
          <table className="tk-table tk-insider-table">
            <thead>
              <tr>
                <th>{t("ticker.col_date")}</th>
                <th>Insider</th>
                <th>{t("ticker.col_role")}</th>
                <th>{t("ticker.col_type")}</th>
                <th>{t("ticker.col_shares")}</th>
                <th>{t("ticker.col_price")}</th>
                <th>{t("ticker.col_value")}</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((trade, index) => (
                <tr key={`${trade.date}-${trade.insider}-${index}`}>
                  <td>
                    {trade.date ? calendarDay(trade.date) : DASH}
                    {filedLate(trade) ? (
                      <span className="tk-muted tk-cell-sub">
                        {t("ticker.insider_filed", { day: calendarDay(trade.filed!) })}
                      </span>
                    ) : null}
                  </td>
                  <td>{trade.insider}</td>
                  <td className="tk-muted">{trade.role}</td>
                  <td>
                    {codeLabel(t, trade)}
                    {buyReading(t, trade) ? (
                      <span className="tk-muted tk-cell-sub">
                        {buyReading(t, trade)}
                      </span>
                    ) : null}
                  </td>
                  <td className={trade.shares >= 0 ? "tk-is-green" : "tk-is-red"}>
                    {decimal(trade.shares, { digits: 0, signed: "always" }) ?? DASH}
                  </td>
                  <td>{insiderPrice(trade.price, trade.currency)}</td>
                  <td
                    className={
                      trade.value === null
                        ? undefined
                        : trade.value >= 0
                          ? "tk-is-green"
                          : "tk-is-red"
                    }
                  >
                    {insiderValue(trade.value, trade.currency)}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </Scroll>
      )}
      {showTrades ? <Note>{t("ticker.signed_caption")}</Note> : null}
    </Card>
  );
}

/**
 * What kind of transaction a row is, in the reader's language: the catalog's
 * word for the Form 4 code, then the English one the API sends, so a code this
 * catalog has not heard of still reads as a word rather than a lone letter.
 */
function codeLabel(t: Translate, trade: Insiders["trades"][number]): string {
  return orElse(t, `ticker.insider_code_${trade.code}`, trade.label || trade.code);
}

/**
 * Filed days after the trade: the market learned of it only then, and part of
 * the move a buy predicts happens before anyone outside can act. Two business
 * days is the rule, so only a later filing is worth a line.
 */
function filedLate(trade: Insiders["trades"][number]): boolean {
  if (!trade.filed || !trade.date) return false;
  const days = (Date.parse(trade.filed) - Date.parse(trade.date)) / 86_400_000;
  return days > 4;
}

/**
 * What a trade says beyond its size. A buy: off the insider's usual calendar
 * or on it, and how much it grew their stake. A sell: whether it was set up
 * in advance (10b5-1) or sold to pay tax, which is why it is not in the net.
 * Empty for anything else.
 */
function buyReading(t: Translate, trade: Insiders["trades"][number]): string {
  if (trade.basis === "plan") return t("ticker.insider_basis_plan");
  if (trade.basis === "cover") return t("ticker.insider_basis_cover");
  const parts: string[] = [];
  if (trade.pattern === "not_routine")
    parts.push(t("ticker.insider_pattern_not_routine"));
  else if (trade.pattern === "routine") parts.push(t("ticker.insider_pattern_routine"));
  if (trade.stake_pct != null && trade.stake_pct > 0) {
    parts.push(
      t("ticker.insider_stake", {
        pct: percent(trade.stake_pct, { points: true, digits: 0, signed: "always" }),
      }),
    );
  }
  return parts.join(" · ");
}

function Line({
  label,
  value,
  tone,
}: {
  label: string;
  value: string;
  tone?: "green" | "red";
}) {
  return (
    <p className="tk-stack-line">
      <span>{label}</span>
      <span className={tone ? `tk-is-${tone}` : undefined}>{value}</span>
    </p>
  );
}

// ---------------------------------------------------------------------- fund

export function FundSection({
  fund,
  holdings = true,
}: {
  fund: Fund;
  /**
   * The asset mix, sector chart and top holdings. Off for a money-market fund:
   * its basket is deposits, bills and repos rolled weekly — a pie of "Other
   * 100%" and a list of repo lines tell the reader nothing the yield does not,
   * so the card closes on what that kind of fund is instead.
   */
  holdings?: boolean;
}) {
  const t = useT();
  if (!fund.is_fund) return null;
  const cef = fund.closed_end ?? null;
  // What kind of wrapper it is, who runs it, what it is classified as — the
  // three facts that decide whether the rest of the card is worth reading.
  const meta = [
    cef ? t("ticker.cef_kind") : fund.legal_type,
    fund.category,
    fund.family,
  ]
    .filter(Boolean)
    .join(" · ");
  return (
    <Card title={t("ticker.fund_profile")} note={meta || fund.name}>
      {cef ? (
        <>
          <CefTiles fund={fund} cef={cef} />
          <CefChecks fund={fund} cef={cef} />
        </>
      ) : (
        <>
          <FundTiles fund={fund} />
          {fund.aum !== null && fund.aum < SMALL_FUND ? (
            <Banner tone="warn">
              <Bold text={t("ticker.fund_small")} />
            </Banner>
          ) : null}
          {fund.wrapper ? <WrapperLines fund={fund} wrapper={fund.wrapper} /> : null}
        </>
      )}
      {/* Stocks / bonds / cash, which is what says whether the sector chart
          below is the whole story or a third of it. */}
      {holdings && fund.asset_classes.length > 0 ? (
        <Note>
          {`${t("ticker.fund_assets")} ${fund.asset_classes
            .map(
              ([label, weight]) =>
                `${label} ${percent(weight, { digits: 1, tight: true }) ?? DASH}`,
            )
            .join(" · ")}`}
        </Note>
      ) : null}
      {holdings ? (
        <>
          <FundExposure fund={fund} />
          <FundHoldings fund={fund} />
        </>
      ) : null}
      <Note>
        {cef
          ? t("ticker.cef_caption")
          : holdings
            ? t("ticker.fund_caption")
            : t("ticker.cash_caption")}
      </Note>
    </Card>
  );
}

/**
 * Under this a fund is the size issuers close or merge: the money comes back,
 * but on their date, and as a sale for tax.
 */
const SMALL_FUND = 100e6;

/** The currency an exposure's stocks are mostly priced in; null for a mix. */
const EXPOSURE_CURRENCY: Record<string, string> = {
  us: "USD",
  nasdaq: "USD",
  world: "USD",
  japan: "JPY",
  europe: "EUR",
  china: "HKD",
};

/** Exposures whose dividends are mostly American, so the domicile's treaty bites. */
const US_DIVIDENDS = new Set(["us", "nasdaq", "world"]);

function clock(iso: string, lang: string): string {
  return new Intl.DateTimeFormat(lang, { hour: "2-digit", minute: "2-digit" }).format(
    new Date(iso),
  );
}

/**
 * What the wrapper around the basket is — the facts that make two lines of
 * one index different purchases — then what the domicile costs in withheld
 * dividends, which currency actually moves it, and when it is cheapest to
 * trade. Each line only when the fund's name or ISIN says it.
 */
function WrapperLines({ fund, wrapper }: { fund: Fund; wrapper: FundWrapper }) {
  const t = useT();
  const lang = useLang();
  const country = (code: string) => {
    try {
      return new Intl.DisplayNames([lang], { type: "region" }).of(code) ?? code;
    } catch {
      return code;
    }
  };
  const facts = [
    wrapper.share_class === "acc"
      ? t("ticker.fund_acc")
      : wrapper.share_class === "dist"
        ? t("ticker.fund_dist")
        : null,
    wrapper.domicile
      ? t("ticker.fund_domicile", { country: country(wrapper.domicile) })
      : null,
    wrapper.ucits ? "UCITS" : null,
    wrapper.synthetic ? t("ticker.fund_synthetic") : null,
    wrapper.tracks ? t("ticker.fund_tracks", { index: wrapper.tracks }) : null,
  ].filter(Boolean);
  const usDividends = US_DIVIDENDS.has(wrapper.exposure ?? "");
  const domicile = wrapper.domicile;
  const withheld =
    domicile === "US"
      ? t("ticker.fund_us_kid")
      : !usDividends
        ? null
        : domicile === "IE"
          ? t("ticker.fund_wht_ie")
          : domicile && ["LU", "DE", "FR"].includes(domicile)
            ? t("ticker.fund_wht_eu", { country: country(domicile) })
            : null;
  const quoted = fund.traded_currency ?? fund.currency;
  const held = EXPOSURE_CURRENCY[wrapper.exposure ?? ""] ?? null;
  const currency = wrapper.hedged
    ? t("ticker.fund_currency_hedged", { ccy: wrapper.hedged })
    : quoted && wrapper.exposure && held !== quoted
      ? t("ticker.fund_currency", {
          quoted,
          held: held ?? t("ticker.fund_currency_mix"),
        })
      : null;
  const window = wrapper.underlying_closed
    ? t("ticker.fund_window_closed")
    : wrapper.window_start && wrapper.window_end
      ? t("ticker.fund_window", {
          from: clock(wrapper.window_start, lang),
          to: clock(wrapper.window_end, lang),
        })
      : null;
  return (
    <>
      {facts.length ? <Note>{facts.join(" · ")}</Note> : null}
      {[withheld, currency, window].map((line) =>
        line ? <Note key={line}>{line}</Note> : null,
      )}
    </>
  );
}

/**
 * Cost, size and income — a fund's answer to the KPI grid.
 *
 * Every tile stands on its own and prints "n/a" rather than the section hiding:
 * Yahoo's coverage of UCITS lines is thin (often no AUM, no category, no yield)
 * and the profile is still worth showing. A bond sleeve swaps the top-ten
 * concentration tile — meaningless when Yahoo publishes no basket for it — for
 * effective duration, which is what a rate move acts on.
 */
function FundTiles({ fund }: { fund: Fund }) {
  const t = useT();
  const lang = useLang();
  const na = t("ticker.na");
  const bonds =
    fund.is_bond_fund || (fund.bond_duration !== null && !fund.holdings.length);
  const cell = (value: string) => (value === DASH ? na : value);
  const tiles: [string, string, string][] = [
    [
      "ticker.fund_ter",
      cell(percent(fund.expense_ratio, { digits: 2, tight: true }) ?? DASH),
      "ticker.fund_ter_help",
    ],
    [
      "ticker.fund_aum",
      cell(
        compact(fund.aum, { prefix: currencySymbol(fund.currency), digits: 1 }) ?? DASH,
      ),
      "ticker.fund_aum_help",
    ],
    [
      "ticker.fund_yield",
      cell(percent(fund.dividend_yield, { digits: 2, tight: true }) ?? DASH),
      "ticker.fund_yield_help",
    ],
    [
      "ticker.fund_turnover",
      cell(percent(fund.turnover, { digits: 1, tight: true }) ?? DASH),
      "ticker.fund_turnover_help",
    ],
    [
      "ticker.fund_capture",
      fund.capture
        ? `${percent(fund.capture.up, { digits: 0, tight: true })} / ${percent(fund.capture.down, { digits: 0, tight: true })}`
        : na,
      "ticker.fund_capture_help",
    ],
    [
      "ticker.fund_capture_3y",
      fund.capture_3y
        ? `${percent(fund.capture_3y.up, { digits: 0, tight: true })} / ${percent(fund.capture_3y.down, { digits: 0, tight: true })}`
        : na,
      "ticker.fund_capture_help",
    ],
    bonds
      ? [
          "ticker.fund_duration",
          fund.bond_duration === null ? na : num(fund.bond_duration, 2),
          "ticker.fund_duration_help",
        ]
      : [
          "ticker.fund_top10",
          fund.holdings.length
            ? cell(percent(fund.disclosed_weight, { digits: 1, tight: true }) ?? DASH)
            : na,
          "ticker.fund_top10_help",
        ],
    [
      "ticker.fund_traded",
      cell(
        compact(fund.average_traded ?? null, {
          prefix: currencySymbol(fund.traded_currency ?? fund.currency),
          digits: 1,
        }) ?? DASH,
      ),
      "ticker.fund_traded_help",
    ],
  ];
  const capture = fund.capture;
  const capture3y = fund.capture_3y;
  // The index and the first month are said beside the figure: a ratio read
  // against one index from one month is not the same claim as another.
  const monthOf = (iso: string) =>
    new Intl.DateTimeFormat(lang, { month: "short", year: "numeric" }).format(
      new Date(`${iso}T00:00:00Z`),
    );
  return (
    <>
      <KpiGrid>
        {tiles.map(([label, value, help]) => (
          <Kpi key={label} label={t(label)} value={value} help={t(help)} />
        ))}
      </KpiGrid>
      {capture ? (
        <Note>
          {t("ticker.fund_capture_note", {
            index: capture.benchmark,
            since: monthOf(capture.since),
            months: capture.months,
          })}
        </Note>
      ) : null}
      {capture3y ? (
        <Note>
          {t("ticker.fund_capture_3y_note", {
            index: capture3y.benchmark,
            since: monthOf(capture3y.since),
          })}
        </Note>
      ) : null}
    </>
  );
}

/**
 * Where a closed-end fund figure came from, in words. A switch of literal
 * keys, so the parity scan sees every one.
 */
function sourceLabel(t: Translate, source: FigureSource, navSymbol: string): string {
  switch (source) {
    case "yahoo":
      return t("ticker.cef_src_yahoo");
    case "yahoo_nav":
      return t("ticker.cef_src_yahoo_nav", { symbol: navSymbol });
    case "edgar_xbrl":
      return t("ticker.cef_src_edgar_xbrl");
    case "edgar_nport":
      return t("ticker.cef_src_edgar_nport");
    default:
      return source;
  }
}

function metricLabel(t: Translate, metric: string): string {
  return metric === "premium"
    ? t("ticker.cef_metric_premium")
    : t("ticker.cef_metric_nav");
}

/**
 * The line under a tile: which source, as of when — or, with no figure, which
 * sources were asked. Never blank: an empty tile that does not say who was
 * asked reads as "nobody looked".
 */
function provenance(
  t: Translate,
  figure: SourcedFigure,
  navSymbol: string,
  lead?: string,
): string {
  const named = (list: FigureSource[]) =>
    list.map((source) => sourceLabel(t, source, navSymbol)).join(", ");
  if (figure.value === null || figure.source === null) {
    return figure.tried.length
      ? t("ticker.cef_tried", { sources: named(figure.tried) })
      : t("ticker.na");
  }
  return [lead, sourceLabel(t, figure.source, navSymbol), calendarDay(figure.as_of)]
    .filter(Boolean)
    .join(" · ");
}

/**
 * A closed-end fund's own tiles. It trades at a price of its own against the
 * value of its holdings, so NAV and the premium lead; cost, income, size and
 * leverage follow, each from the filing or feed that publishes it.
 */
function CefTiles({ fund, cef }: { fund: Fund; cef: ClosedEnd }) {
  const t = useT();
  const na = t("ticker.na");
  const sym = currencySymbol(fund.currency);
  const cell = (value: string) => (value === DASH ? na : value);
  const priced = (value: number | null) =>
    value === null ? na : `${sym}${money(value, { digits: 2 }) ?? DASH}`;
  const premiumLead =
    cef.premium.source === "yahoo_nav" && cef.price.value !== null
      ? t("ticker.cef_premium_lead", {
          price: priced(cef.price.value),
          nav: cef.price.as_of === cef.premium.as_of ? priced(navOn(cef)) : na,
        })
      : undefined;
  const tiles: [string, string, string, string][] = [
    [
      t("ticker.cef_nav"),
      priced(cef.nav.value),
      t("ticker.cef_nav_help"),
      provenance(t, cef.nav, cef.nav_symbol),
    ],
    [
      t("ticker.cef_premium"),
      cell(
        percent(cef.premium.value, { digits: 2, signed: "always", tight: true }) ??
          DASH,
      ),
      t("ticker.cef_premium_help"),
      provenance(t, cef.premium, cef.nav_symbol, premiumLead),
    ],
    [
      t("ticker.cef_distribution"),
      cell(percent(cef.distribution_rate.value, { digits: 2, tight: true }) ?? DASH),
      t("ticker.cef_distribution_help"),
      provenance(t, cef.distribution_rate, cef.nav_symbol),
    ],
    [
      t("ticker.fund_ter"),
      cell(percent(cef.expense_ratio.value, { digits: 2, tight: true }) ?? DASH),
      t("ticker.cef_ter_help"),
      provenance(t, cef.expense_ratio, cef.nav_symbol),
    ],
    [
      t("ticker.cef_net_assets"),
      cell(
        compact(cef.net_assets.value, {
          prefix: currencySymbol(fund.currency),
          digits: 1,
        }) ?? DASH,
      ),
      t("ticker.cef_net_assets_help"),
      provenance(t, cef.net_assets, cef.nav_symbol),
    ],
    [
      t("ticker.cef_leverage"),
      cell(percent(cef.leverage.value, { digits: 1, tight: true }) ?? DASH),
      t("ticker.cef_leverage_help"),
      provenance(t, cef.leverage, cef.nav_symbol),
    ],
  ];
  return (
    <KpiGrid>
      {tiles.map(([label, value, help, note]) => (
        <Kpi key={label} label={label} value={value} help={help} note={note} />
      ))}
    </KpiGrid>
  );
}

/**
 * The NAV the premium was computed against: the price and premium share a
 * session, so NAV = price ÷ (1 + premium) is that session's, not the latest.
 */
function navOn(cef: ClosedEnd): number | null {
  const { price, premium } = cef;
  if (price.value === null || premium.value === null || premium.value === -1)
    return null;
  return price.value / (1 + premium.value);
}

/**
 * EDGAR against Yahoo, on EDGAR's date. A disagreement is a warning with both
 * numbers in it — the page does not pick one — and a comparison that could
 * not be made says so rather than passing for agreement.
 */
function CefChecks({ fund, cef }: { fund: Fund; cef: ClosedEnd }) {
  const t = useT();
  const sym = currencySymbol(fund.currency);
  const shown = (check: SourceCheck, value: number | null) =>
    value === null
      ? t("ticker.na")
      : check.metric === "premium"
        ? (percent(value, { digits: 2, signed: "always", tight: true }) ?? DASH)
        : `${sym}${money(value, { digits: 2 }) ?? DASH}`;
  if (cef.checks.length === 0) return <Note>{t("ticker.cef_check_absent")}</Note>;
  return (
    <>
      {cef.checks.map((check) => {
        const slots = {
          metric: metricLabel(t, check.metric),
          date: calendarDay(check.as_of),
          official: shown(check, check.official),
          official_source: sourceLabel(t, check.official_source, cef.nav_symbol),
          market: shown(check, check.market),
          market_source: sourceLabel(t, check.market_source, cef.nav_symbol),
        };
        if (check.agree === false) {
          return (
            <Banner key={check.metric} tone="warn">
              <Bold text={t("ticker.cef_check_off", slots)} />
            </Banner>
          );
        }
        return (
          <Note key={check.metric}>
            {check.agree
              ? t("ticker.cef_check_ok", slots)
              : t("ticker.cef_check_none", slots)}
          </Note>
        );
      })}
    </>
  );
}

/**
 * The disclosed basket. Yahoo publishes the top ten only, so the caption says
 * what the rows add up to: a reader who sees ten names must not read them as
 * the whole fund.
 */
function FundHoldings({ fund }: { fund: Fund }) {
  const t = useT();
  if (fund.holdings.length === 0) return <Note>{t("ticker.fund_no_holdings")}</Note>;
  return (
    <>
      <Scroll>
        <table className="tk-table tk-holdings">
          <thead>
            <tr>
              <th>{t("ticker.fund_holding")}</th>
              <th>{t("ticker.fund_weight")}</th>
            </tr>
          </thead>
          <tbody>
            {fund.holdings.map((holding) => (
              <tr key={holding.symbol || holding.name}>
                <td>
                  {/* House rule: every symbol on screen opens its analysis, and
                      reads under the app's own name for it ("Nvidia"), not
                      Yahoo's "NVIDIA Corp", which would name one company two
                      ways across two screens. A line Yahoo gives no symbol for
                      has no page to open, so its own name is all there is. */}
                  {holding.symbol ? (
                    <TickerCell ticker={holding.symbol} />
                  ) : (
                    <span className="tk-muted">{holding.name || DASH}</span>
                  )}
                </td>
                {/* Weights arrive as fractions; scaling once, here. */}
                <td>{percent(holding.weight, { digits: 2, tight: true }) ?? DASH}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </Scroll>
      <Note>
        {fund.closed_end
          ? t("ticker.cef_holdings_caption", {
              n: fund.holdings.length,
              count: fund.closed_end.holdings_count ?? DASH,
              date: fund.closed_end.holdings_as_of
                ? calendarDay(fund.closed_end.holdings_as_of)
                : DASH,
              pct: percent(fund.disclosed_weight, { digits: 1, tight: true }) ?? DASH,
            })
          : t("ticker.fund_holdings_caption", {
              n: fund.holdings.length,
              pct: percent(fund.disclosed_weight, { digits: 1, tight: true }) ?? DASH,
            })}
      </Note>
    </>
  );
}

// --------------------------------------------------------------- comparables

export function ComparablesSection({
  comps,
  onShown,
  children,
}: {
  /** null until a peer is picked or the rivals are filled in. */
  comps: Comparables | null;
  /** The card is on show (`ui/Fold`): when the page fills in the rivals. */
  onShown?: () => void;
  /** The picker, which sits inside the card above the table. */
  children?: ReactNode;
}) {
  const t = useT();
  const mobile = useMobile();
  const note = [
    comps && Object.keys(comps.medals).length ? t("ticker.medals_caption") : "",
    comps && Object.keys(comps.outliers ?? {}).length
      ? t("ticker.comps_flag_caption")
      : "",
  ]
    .filter(Boolean)
    .join(" ");
  return (
    <Card
      fold="comparables"
      title={t("ticker.comparables")}
      note={note || undefined}
      onShown={onShown}
    >
      {children}
      {!comps ? <Note>{t("ticker.pick_peers")}</Note> : null}
      {comps ? (
        mobile ? (
          <CompsCards comps={comps} />
        ) : (
          <CompsGrid comps={comps} />
        )
      ) : null}
    </Card>
  );
}

/** A cell over 3σ from the others' median carries a mark, not only a hue. */
function CompsValue({
  comps,
  ticker,
  row,
}: {
  comps: Comparables;
  ticker: string;
  row: number;
}) {
  const t = useT();
  const cell = comps.rows[ticker]?.[row] ?? DASH;
  if (!comps.outliers?.[ticker]?.includes(row)) return <>{cell}</>;
  return (
    <span className="tk-comps-out" title={t("ticker.comps_flag")}>
      {cell}
      <span aria-label={t("ticker.comps_flag")}> •</span>
    </span>
  );
}

/** The rivals' middle, the subject's own column read against it. */
function hasBand(comps: Comparables): boolean {
  return (comps.peer_median ?? []).some(Boolean);
}

/** Peers across the columns: reads at a glance on a desktop. */
function CompsGrid({ comps }: { comps: Comparables }) {
  const t = useT();
  const [subject, ...rivals] = comps.tickers;
  const band = hasBand(comps);
  const head = (ticker: string) => (
    <th key={ticker}>
      {comps.medals[ticker] ? `${comps.medals[ticker]} ` : ""}
      <TickerCell className="tk-ticker" name={false} ticker={ticker} />
    </th>
  );
  const cell = (ticker: string, row: number) => (
    <td key={ticker}>
      <CompsValue comps={comps} ticker={ticker} row={row} />
    </td>
  );
  return (
    <Scroll>
      <table className="tk-table tk-comps">
        <thead>
          <tr>
            <th />
            {subject ? head(subject) : null}
            {band ? <th className="tk-comps-mid">{t("ticker.comps_median")}</th> : null}
            {rivals.map(head)}
          </tr>
        </thead>
        <tbody>
          {comps.labels.map((label, row) => (
            <tr key={label}>
              <th scope="row">{label}</th>
              {subject ? cell(subject, row) : null}
              {band ? (
                <td className="tk-comps-mid">
                  {comps.peer_median[row] || DASH}
                  {comps.peer_range[row] ? (
                    <span className="tk-comps-range" title={t("ticker.comps_range")}>
                      {comps.peer_range[row]}
                    </span>
                  ) : null}
                </td>
              ) : null}
              {rivals.map((ticker) => cell(ticker, row))}
            </tr>
          ))}
        </tbody>
      </table>
    </Scroll>
  );
}

/**
 * The same grid transposed: one card per peer, one KPI per line.
 *
 * A wide table on a 390px screen either pans sideways or squeezes every column
 * to three characters, and a short card beats a complete one there.
 */
function CompsCards({ comps }: { comps: Comparables }) {
  const t = useT();
  const card = (ticker: string) => (
    <div className="tk-stack-card" key={ticker}>
      <p className="tk-stack-title">
        {comps.medals[ticker] ? `${comps.medals[ticker]} ` : ""}
        <TickerCell className="tk-ticker" name={false} ticker={ticker} />
      </p>
      {comps.labels.map((label, row) => {
        const cell = comps.rows[ticker]?.[row];
        if (!cell || cell === "n/a") return null;
        return (
          <p className="tk-stack-line" key={label}>
            <span>{label}</span>
            <CompsValue comps={comps} ticker={ticker} row={row} />
          </p>
        );
      })}
    </div>
  );
  const [subject, ...rivals] = comps.tickers;
  return (
    <div className="tk-stack">
      {subject ? card(subject) : null}
      {hasBand(comps) ? (
        <div className="tk-stack-card">
          <p className="tk-stack-title">{t("ticker.comps_median")}</p>
          {comps.labels.map((label, row) =>
            comps.peer_median[row] ? (
              <Line
                key={label}
                label={label}
                value={`${comps.peer_median[row]} (${comps.peer_range[row]})`}
              />
            ) : null,
          )}
        </div>
      ) : null}
      {rivals.map(card)}
    </div>
  );
}
