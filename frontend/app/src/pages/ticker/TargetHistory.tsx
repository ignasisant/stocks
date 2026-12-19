/**
 * The analysts' median price target month by month, beside the close of each
 * month. Shows whether the street raised its target while the price fell (or
 * the reverse); an opinion's track record, never a forecast.
 */

import { useLang, useT } from "../../shell/i18n";
import { DASH, decimal, isNum, moneyIn } from "../../shell/format";
import { calendarDay } from "../../shell/dates";
import { chart as palette, series as seriesHues } from "../../shell/theme";
import { useWidth } from "../../shell/useWidth";
import { Kpi, KpiGrid } from "../../ui/Kpi";
import { Chart, Legend, YGrid, bounds, frame, scale, summary } from "./plot";
import { Card } from "./ui";
import type { TargetHistory, TargetMonth } from "./types";

const FALLBACK = 760;
const pct = (v: number | null | undefined) =>
  isNum(v) ? `${decimal(v, { digits: 1, signed: "always" })}%` : DASH;

/** Percent change of the target from `back` months before the last point. */
export function targetChange(months: TargetMonth[], back: number): number | null {
  const last = months[months.length - 1];
  const then = months[months.length - 1 - back];
  if (!last || !then || then.target <= 0) return null;
  return (last.target / then.target - 1) * 100;
}

export function TargetHistorySection({
  data,
  currency,
}: {
  data: TargetHistory;
  currency: string | null;
}) {
  const t = useT();
  const lang = useLang();
  const colors = palette();
  const hues = seriesHues();
  const [node, measured] = useWidth(FALLBACK);
  const months = data.months;
  if (months.length < 3) return null;
  const last = months[months.length - 1] as TargetMonth;
  const money = (v: number) =>
    (currency
      ? moneyIn(lang, currency)(v, { digits: 0 })
      : decimal(v, { digits: 0 })) ?? DASH;
  const box = frame({
    width: measured,
    height: measured < 480 ? 220 : 280,
    left: 52,
    right: measured < 480 ? 8 : 16,
  });
  const range = bounds([months.map((m) => m.target), months.map((m) => m.price)]);
  if (!range) return null;
  const x = scale(0, months.length - 1, box.left, box.width - box.right);
  const y = scale(range.lo, range.hi, box.height - box.bottom, box.top);
  const line = (pick: (m: TargetMonth) => number) =>
    months
      .map((m, i) => `${i ? "L" : "M"}${x(i).toFixed(1)},${y(pick(m)).toFixed(1)}`)
      .join("");
  const targetColor = hues[1] ?? colors.brandAccent;
  const priceColor = hues[0] ?? colors.brandAccent;
  const first = months[0] as TargetMonth;
  const gap = (last.target / last.price - 1) * 100;
  return (
    <Card
      fold="targets"
      title={t("ticker.targets_title")}
      note={t("ticker.targets_caption")}
    >
      <KpiGrid>
        <Kpi
          label={t("ticker.targets_now")}
          value={money(last.target)}
          note={t("ticker.targets_firms", { n: last.firms })}
        />
        <Kpi
          label={t("ticker.targets_gap")}
          value={pct(gap)}
          note={t("ticker.targets_gap_note", { price: money(last.price) })}
        />
        <Kpi
          label={t("ticker.targets_3m")}
          value={pct(targetChange(months, 3))}
          note={t("ticker.targets_target")}
        />
        <Kpi
          label={t("ticker.targets_12m")}
          value={pct(targetChange(months, 12))}
          note={t("ticker.targets_target")}
        />
      </KpiGrid>
      <div className="tk-plot" ref={node}>
        <Chart
          frame={box}
          label={summary(
            t("ticker.targets_title"),
            calendarDay(first.day, lang, true) ?? first.day,
            calendarDay(last.day, lang, true) ?? last.day,
            `${money(last.target)} / ${money(last.price)}`,
          )}
        >
          <YGrid frame={box} lo={range.lo} hi={range.hi} format={money} count={4} />
          <path
            className="tk-line"
            d={line((m) => m.price)}
            stroke={priceColor}
            strokeWidth={2}
          />
          <path
            className="tk-line"
            d={line((m) => m.target)}
            stroke={targetColor}
            strokeWidth={2}
            strokeDasharray="5 4"
          />
          <g className="tk-xlabels">
            {[0, months.length - 1].map((i) => (
              <text
                key={i}
                x={x(i)}
                y={box.height - 8}
                textAnchor={i === 0 ? "start" : "end"}
              >
                {calendarDay((months[i] as TargetMonth).day, lang, true)}
              </text>
            ))}
          </g>
        </Chart>
      </div>
      <Legend
        items={[
          { label: t("ticker.targets_price"), color: priceColor },
          { label: t("ticker.targets_median"), color: targetColor, dashed: true },
        ]}
      />
      <p className="tk-note">{t("ticker.targets_note", { n: months.length })}</p>
    </Card>
  );
}
