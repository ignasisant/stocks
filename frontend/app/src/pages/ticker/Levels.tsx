/**
 * Where the price sits among the levels a chart reader watches (averages, the
 * year's closing extremes, the last quarter's low) and five trend checks.
 * Timing context, never a forecast and never a reason to buy.
 */

import { useLang, useT } from "../../shell/i18n";
import { DASH, decimal, isNum, moneyIn } from "../../shell/format";
import { calendarDay } from "../../shell/dates";
import { majorUnit } from "./AddTrade";
import { Card, Tag } from "./ui";
import type { Levels, PriceLevel, TrendCheck } from "./types";

const pct = (v: number | null | undefined) =>
  isNum(v) ? `${decimal(v, { digits: 1, signed: "always" })}%` : DASH;

/** The row's resistance / support side, from where the level sits. */
export const sideOf = (l: PriceLevel): "resistance" | "support" =>
  l.dist_pct >= 0 ? "resistance" : "support";

/** How many checks pass, and the word that goes with the count. */
export function verdict(checks: TrendCheck[]): {
  passed: number;
  total: number;
  tone: "green" | "red" | "orange";
  key: "up" | "down" | "mixed";
} {
  const passed = checks.filter((c) => c.ok).length;
  const total = checks.length;
  const share = total ? passed / total : 0;
  if (share >= 0.8) return { passed, total, tone: "green", key: "up" };
  if (share <= 0.2) return { passed, total, tone: "red", key: "down" };
  return { passed, total, tone: "orange", key: "mixed" };
}

/** The level just above the price, where a recovery meets its first test. */
export function nextAbove(levels: PriceLevel[]): PriceLevel | null {
  const above = levels.filter((l) => l.dist_pct > 0);
  return above.length ? above.reduce((a, b) => (b.price < a.price ? b : a)) : null;
}

export function LevelsSection({
  data,
  currency,
}: {
  data: Levels;
  currency: string | null;
}) {
  const t = useT();
  const lang = useLang();
  if (!isNum(data.price) || !data.levels.length) return null;
  const price = (v: number) => {
    const unit = majorUnit(currency, v);
    return (
      (unit.currency
        ? moneyIn(lang, unit.currency)(unit.price ?? v, { digits: 2 })
        : decimal(unit.price ?? v, { digits: 2 })) ?? DASH
    );
  };
  const name = (l: PriceLevel) => {
    const base = t(`ticker.levels_${l.kind}`);
    return l.day ? `${base} · ${calendarDay(l.day, lang, false)}` : base;
  };
  const rows: (PriceLevel | "now")[] = [];
  let placed = false;
  for (const l of data.levels) {
    if (!placed && l.dist_pct < 0) {
      rows.push("now");
      placed = true;
    }
    rows.push(l);
  }
  if (!placed) rows.push("now");
  const v = verdict(data.checks);
  const first = nextAbove(data.levels);
  const checkValue = (c: TrendCheck) =>
    c.kind === "momentum" ? pct(c.a) : `${price(c.a)} / ${price(c.b ?? 0)}`;
  return (
    <Card
      fold="levels"
      title={t("ticker.levels_title")}
      note={t("ticker.levels_caption")}
    >
      <div className="tk-levels">
        <div>
          <h3 className="tk-subhead">{t("ticker.levels_near")}</h3>
          <ul className="tk-levels-list">
            {rows.map((r) =>
              r === "now" ? (
                <li key="now" className="tk-levels-row tk-levels-now">
                  <Tag>{t("ticker.levels_price")}</Tag>
                  <span>{t("ticker.levels_today")}</span>
                  <b>{price(data.price as number)}</b>
                  <span />
                </li>
              ) : (
                <li key={r.kind} className="tk-levels-row">
                  <Tag tone={sideOf(r) === "resistance" ? "red" : "green"}>
                    {t(`ticker.levels_${sideOf(r)}`)}
                  </Tag>
                  <span>{name(r)}</span>
                  <b>{price(r.price)}</b>
                  <span className={r.dist_pct >= 0 ? "tk-is-up" : "tk-is-down"}>
                    {pct(r.dist_pct)}
                  </span>
                </li>
              ),
            )}
          </ul>
        </div>
        {data.checks.length ? (
          <div>
            <h3 className="tk-subhead">
              {t("ticker.levels_trend", { passed: v.passed, total: v.total })}{" "}
              <Tag tone={v.tone}>{t(`ticker.levels_state_${v.key}`)}</Tag>
            </h3>
            <ul className="tk-levels-list">
              {data.checks.map((c) => (
                <li key={c.kind} className="tk-levels-check">
                  <span
                    className={c.ok ? "tk-is-up" : "tk-is-down"}
                    role="img"
                    aria-label={c.ok ? t("ticker.levels_yes") : t("ticker.levels_no")}
                  >
                    {c.ok ? "✓" : "✕"}
                  </span>
                  <span>{t(`ticker.levels_${c.kind}`)}</span>
                  <b>{checkValue(c)}</b>
                </li>
              ))}
            </ul>
            {first ? (
              <p className="tk-note">
                {t("ticker.levels_first", {
                  level: t(`ticker.levels_${first.kind}`).toLocaleLowerCase(lang),
                  pct: pct(first.dist_pct),
                })}
              </p>
            ) : null}
          </div>
        ) : null}
      </div>
      <p className="tk-note">{t("ticker.levels_foot")}</p>
    </Card>
  );
}
