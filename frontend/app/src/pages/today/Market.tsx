/**
 * The market read every account shares: macro and trends.
 *
 * Written once a morning for everyone (`chat/today_market.py`): the figures
 * are computed — yields, the Fed and the ECB with the days to their next
 * decision, inflation in the US and the euro area, the risk-appetite regime,
 * how many sectors hold their long average, which lead and which trail the
 * S&P 500 over the month, crypto sentiment — and, when the model wrote the
 * read, a few lines on what they mean (a computed read's lines only repeat
 * the tiles, so they are not drawn). Each tile stands on its own, so a source
 * that did not answer costs a tile and never the section.
 *
 * Rates are a level, not a move to cheer: their monthly change is a grey
 * chip, never green or red.
 */

import type { ReactNode } from "react";
import { useLang, useT } from "../../shell/i18n";
import { Link } from "../../shell/router";
import { Kpi, KpiGrid, type ChipSpec } from "../../ui/Kpi";
import { monthDay, type Translate } from "../home/format";
import { leadersLaggards, marketSplit } from "./card";
import type { MarketCard, MarketLine, MarketSector } from "./types";
import { decimal, percent } from "../../shell/format";
import { TickerCell } from "../../shell/tickers";

/** A change in basis points as a grey chip: "+8 bp". */
function bpChip(bp: number | null, lang: string, t: Translate): ChipSpec | null {
  if (bp === null || !Number.isFinite(bp)) return null;
  const text = decimal(bp, { lang, digits: 0, signed: "always" });
  return text ? { text: t("today.bp", { value: text }), tone: "flat" } : null;
}

/** The model's read of the figures above it: a voice, set apart from them. */
function Written({ lines }: { lines: MarketLine[] }) {
  if (!lines.length) return null;
  return (
    <ul className="td-lines td-voice">
      {lines.map((line, n) => (
        <li key={n}>{line.line}</li>
      ))}
    </ul>
  );
}

/** Rates, central banks and inflation. */
export function Macro({
  market,
  written = true,
}: {
  market: MarketCard;
  /** False where the market card above already lists the model's lines. */
  written?: boolean;
}) {
  const t = useT();
  const lang = useLang();
  const { macro } = marketSplit(market);
  // A policy rate is the bank's own tile when the bank is there.
  const banks = new Set(market.banks.map((bank) => `policy_${bank.bank}`));
  const rates = market.rates.filter((rate) => !banks.has(rate.key));
  const level = (value: number | null) =>
    value === null ? t("home.na") : `${decimal(value, { lang, digits: 2 }) ?? ""}%`;

  const tiles: ReactNode[] = [
    ...rates.map((rate) => (
      <Kpi
        key={rate.key}
        label={t(`today.rate_${rate.key}`)}
        value={
          rate.key === "curve_2s10s"
            ? t("today.bp", {
                value:
                  decimal(rate.value * 100, { lang, digits: 0, signed: "always" }) ??
                  "",
              })
            : level(rate.value)
        }
        chip={bpChip(rate.change_bp, lang, t)}
      />
    )),
    ...market.banks.map((bank) => {
      const next = monthDay(bank.next_date, t);
      const note =
        bank.days === 0
          ? t("today.bank_today")
          : bank.days !== null && next
            ? t("today.bank_next", { days: bank.days, date: next })
            : null;
      return (
        <Kpi
          key={bank.bank}
          label={t(`today.bank_${bank.bank}`)}
          value={level(bank.rate)}
          chip={bpChip(bank.last_move_bp, lang, t)}
          note={note}
        />
      );
    }),
    ...market.inflation.map((row) => (
      <Kpi
        key={row.area}
        label={t(`today.area_${row.area.toLowerCase()}`)}
        value={level(row.headline)}
        note={
          row.core === null
            ? row.period
            : t("today.core", { value: level(row.core), period: row.period })
        }
      />
    )),
  ];

  return (
    <>
      {tiles.length ? <KpiGrid>{tiles}</KpiGrid> : null}
      {written ? <Written lines={macro} /> : null}
      {tiles.length ? <p className="hm-note">{t("today.rates_note")}</p> : null}
      <Link page="sentiment" params={{ tab: "rates" }} className="td-more">
        {t("today.open_pulse_rates")}
      </Link>
    </>
  );
}

function SectorList({
  title,
  sectors,
  reach,
}: {
  title: string;
  sectors: MarketSector[];
  /** The largest gap on either list: the bars share one scale. */
  reach: number;
}) {
  const t = useT();
  const lang = useLang();
  if (!sectors.length) return null;
  return (
    <div className="td-sectors">
      <h3 className="td-sub">{title}</h3>
      <ul>
        {sectors.map((sector) => {
          const month = sector.month ?? 0;
          return (
            <li key={sector.ticker} className="ag-row-reach">
              <TickerCell className="hm-ticker" ticker={sector.ticker} name={false} />
              <span className="td-sector-name">
                {t(`sentiment.sector_${sector.name.toLowerCase().replace(/ /g, "_")}`)}
              </span>
              <span className="td-sector-bar" aria-hidden="true">
                <i
                  className={month < 0 ? "td-bar-down" : "td-bar-up"}
                  style={{
                    width: `${Math.min(100, (Math.abs(month) / reach) * 100)}%`,
                  }}
                />
              </span>
              <span className={`hm-num ${month < 0 ? "td-down" : "td-up"}`}>
                {t("today.pp", {
                  value: decimal(month, { lang, digits: 1, signed: "always" }) ?? "",
                })}
              </span>
            </li>
          );
        })}
      </ul>
    </div>
  );
}

/** The regime, breadth, sector rotation and crypto. */
export function Trends({
  market,
  written = true,
}: {
  market: MarketCard;
  /** False where the market card above already lists the model's lines. */
  written?: boolean;
}) {
  const t = useT();
  const lang = useLang();
  const { trends } = marketSplit(market);
  const { leaders, laggards } = leadersLaggards(market.sectors);
  const { regime, breadth, crypto } = market;
  const reach = Math.max(
    1,
    ...[...leaders, ...laggards].map((sector) => Math.abs(sector.month ?? 0)),
  );

  const tiles: ReactNode[] = [];
  if (regime)
    tiles.push(
      <Kpi
        key="regime"
        label={t("today.regime")}
        value={t(`sentiment.regime_${regime.key}`)}
        note={t("today.regime_note", {
          score: Math.round(regime.score),
          run: regime.run,
        })}
        help={t("today.regime_help")}
      />,
    );
  if (breadth && breadth.sectors_total)
    tiles.push(
      <Kpi
        key="breadth"
        label={t("today.breadth")}
        value={`${breadth.sectors_hits}/${breadth.sectors_total}`}
        note={t("today.breadth_note")}
      />,
    );
  if (crypto?.fear_greed !== null && crypto?.fear_greed !== undefined)
    tiles.push(
      <Kpi
        key="fg"
        label={t("today.fear_greed")}
        value={String(Math.round(crypto.fear_greed))}
        note={
          crypto.fear_greed_week === null
            ? null
            : t("today.fear_greed_week", { value: Math.round(crypto.fear_greed_week) })
        }
      />,
    );
  if (crypto?.btc_dominance !== null && crypto?.btc_dominance !== undefined)
    tiles.push(
      <Kpi
        key="btc"
        label={t("today.btc_dom")}
        value={percent(crypto.btc_dominance / 100, { lang, digits: 1 }) ?? t("home.na")}
      />,
    );

  return (
    <>
      {tiles.length ? <KpiGrid>{tiles}</KpiGrid> : null}
      {leaders.length ? (
        <div className="td-rotation">
          <SectorList title={t("today.leaders")} sectors={leaders} reach={reach} />
          <SectorList title={t("today.laggards")} sectors={laggards} reach={reach} />
        </div>
      ) : null}
      {written ? <Written lines={trends} /> : null}
      <Link page="sentiment" className="td-more">
        {t("today.open_pulse")}
      </Link>
    </>
  );
}
