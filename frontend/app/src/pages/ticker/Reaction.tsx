/**
 * How the price has taken the last reports: the surprise and the move across
 * each, oldest to newest, and the handful of figures that summarise them.
 *
 * Every figure is a count or a mean over the quarters that have both numbers;
 * a quarter Yahoo gave no move for is left out of the mean rather than counted
 * as flat.
 */

import { calendarDay } from "../../shell/dates";
import { useT } from "../../shell/i18n";
import { DASH, decimal, isNum } from "../../shell/format";
import { Kpi, KpiGrid } from "../../ui/Kpi";
import { Card, Note, Scroll } from "./ui";
import type { EarningsReaction, ReactionRow } from "./types";

const signed = (value: number | null, digits = 1) =>
  value === null ? DASH : `${decimal(value, { digits, signed: "always" })}%`;

export type ReactionFigures = {
  quarters: number;
  beats: number;
  judged: number;
  meanMove: number | null;
  biggest: ReactionRow | null;
  kept: number;
  keptOf: number;
};

/** The summary the tiles and the sentence read. Exported for its test. */
export function figures(rows: ReactionRow[]): ReactionFigures {
  const moved = rows.filter((r) => isNum(r.move_pct));
  const judged = rows.filter((r) => r.beat !== null);
  // A jump is kept when, three sessions on, the move still has its sign and at
  // least half its size.
  const jumps = moved.filter((r) => isNum(r.kept_pct) && Math.abs(r.move_pct!) >= 2);
  const kept = jumps.filter(
    (r) =>
      Math.sign(r.kept_pct!) === Math.sign(r.move_pct!) &&
      Math.abs(r.kept_pct!) >= Math.abs(r.move_pct!) / 2,
  );
  return {
    quarters: rows.length,
    beats: judged.filter((r) => r.beat).length,
    judged: judged.length,
    meanMove: moved.length
      ? moved.reduce((sum, r) => sum + Math.abs(r.move_pct!), 0) / moved.length
      : null,
    biggest: moved.reduce<ReactionRow | null>(
      (top, r) => (!top || Math.abs(r.move_pct!) > Math.abs(top.move_pct!) ? r : top),
      null,
    ),
    kept: kept.length,
    keptOf: jumps.length,
  };
}

const SCALE_FLOOR = 5;

/**
 * One column per report, oldest on the left, up above the line and down
 * below. Plain boxes rather than an SVG: text in a scaled SVG shrinks with the
 * card and falls under the phone's 11 px floor.
 */
function Bars({ rows }: { rows: ReactionRow[] }) {
  const t = useT();
  const ordered = [...rows].reverse();
  const top = Math.max(SCALE_FLOOR, ...ordered.map((r) => Math.abs(r.move_pct ?? 0)));
  const first = ordered[0];
  const last = ordered[ordered.length - 1];
  return (
    <figure className="tk-react" aria-label={t("ticker.reaction_chart_label")}>
      <div className="tk-react-plot">
        {ordered.map((r) => {
          const move = r.move_pct;
          const share = isNum(move) ? (Math.abs(move) / top) * 50 : 0;
          return (
            <div
              key={r.date}
              className="tk-react-col"
              title={`${calendarDay(r.date)}: ${signed(move)}`}
            >
              {isNum(move) ? (
                <span
                  className={`tk-react-bar ${move >= 0 ? "tk-react-up" : "tk-react-down"}`}
                  style={{
                    height: `${Math.max(share, 0.8)}%`,
                    ...(move >= 0 ? { bottom: "50%" } : { top: "50%" }),
                  }}
                />
              ) : null}
            </div>
          );
        })}
      </div>
      {first && last ? (
        <figcaption className="tk-react-ends">
          <span>{calendarDay(first.date, undefined, true)}</span>
          <span>{calendarDay(last.date, undefined, true)}</span>
        </figcaption>
      ) : null}
    </figure>
  );
}

export function ReactionSection({ data }: { data: EarningsReaction }) {
  const t = useT();
  const f = figures(data.rows);
  if (!f.quarters) return null;
  return (
    <Card
      fold="reaction"
      title={t("ticker.reaction_title")}
      note={t("ticker.reaction_caption")}
    >
      <KpiGrid>
        <Kpi
          label={t("ticker.reaction_beats")}
          value={f.judged ? `${f.beats}/${f.judged}` : DASH}
          help={t("ticker.reaction_beats_help")}
        />
        <Kpi
          label={t("ticker.reaction_mean")}
          value={f.meanMove === null ? DASH : `±${decimal(f.meanMove, { digits: 1 })}%`}
          help={t("ticker.reaction_mean_help")}
        />
        <Kpi
          label={t("ticker.reaction_kept")}
          value={f.keptOf ? `${f.kept}/${f.keptOf}` : DASH}
          help={t("ticker.reaction_kept_help")}
        />
        <Kpi
          label={t("ticker.reaction_biggest")}
          value={signed(f.biggest?.move_pct ?? null)}
          note={f.biggest ? calendarDay(f.biggest.date) : undefined}
        />
      </KpiGrid>
      <Bars rows={data.rows} />
      <Scroll>
        <table className="tk-table tk-react-table">
          <thead>
            <tr>
              <th>{t("ticker.col_date")}</th>
              <th>{t("ticker.reaction_col_surprise")}</th>
              <th>{t("ticker.reaction_col_move")}</th>
              <th>{t("ticker.reaction_col_kept")}</th>
            </tr>
          </thead>
          <tbody>
            {data.rows.map((r) => (
              <tr key={r.date}>
                <td>{calendarDay(r.date)}</td>
                <td
                  className={
                    r.beat === null ? undefined : r.beat ? "tk-is-up" : "tk-is-down"
                  }
                >
                  {signed(r.surprise_pct)}
                </td>
                <td>{signed(r.move_pct)}</td>
                <td>{signed(r.kept_pct)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </Scroll>
      <Note>{t("ticker.reaction_foot")}</Note>
    </Card>
  );
}
