/**
 * The big funds that hold a company and which way each moved over the last
 * filed quarter. 13F filings arrive up to 45 days after the quarter ends, so
 * the card always says which quarter it is, never "this week".
 */

import { useT } from "../../shell/i18n";
import { calendarDay } from "../../shell/dates";
import { DASH, decimal, isNum } from "../../shell/format";
import { Kpi, KpiGrid } from "../../ui/Kpi";
import { Card, Note, Scroll } from "./ui";
import type { BigHolders, Holder13F } from "./types";

const pct = (value: number | null | undefined, signed = false) =>
  isNum(value)
    ? `${decimal(value, { digits: 1, signed: signed ? "always" : undefined })}%`
    : DASH;

/** The move a row is read as: the filing's own status, else the size of the change. */
export function moveOf(h: Holder13F): "new" | "added" | "cut" | "held" | "sold_out" {
  if (h.status === "new" || h.status === "sold_out") return h.status;
  if (!isNum(h.change_pct)) return "held";
  return h.change_pct >= 2 ? "added" : h.change_pct <= -2 ? "cut" : "held";
}

const TONE = {
  new: "tk-is-up",
  added: "tk-is-up",
  cut: "tk-is-down",
  sold_out: "tk-is-down",
  held: "tk-is-gray",
} as const;

export function BigHoldersSection({ data }: { data: BigHolders }) {
  const t = useT();
  // A fund the source lists with a 0.0 % stake has nothing to show.
  const holders = data.holders.filter((h) => !isNum(h.pct_held) || h.pct_held > 0);
  if (!holders.length && !isNum(data.institutions_pct)) return null;
  const adding = holders.filter((h) => ["new", "added"].includes(moveOf(h))).length;
  const cutting = holders.filter((h) => ["cut", "sold_out"].includes(moveOf(h))).length;
  return (
    <Card
      fold="holders"
      title={t("ticker.holders_title")}
      note={
        data.as_of
          ? t("ticker.holders_caption", {
              date: calendarDay(data.as_of, undefined, true),
            })
          : undefined
      }
    >
      <KpiGrid>
        <Kpi
          label={t("ticker.holders_institutions")}
          value={pct(data.institutions_pct)}
          help={t("ticker.holders_institutions_help")}
        />
        <Kpi label={t("ticker.holders_insiders")} value={pct(data.insiders_pct)} />
        <Kpi
          label={t("ticker.holders_adding")}
          value={String(adding)}
          valueTone={adding > cutting ? "up" : null}
          note={t("ticker.holders_of", { count: holders.length })}
        />
        <Kpi
          label={t("ticker.holders_cutting")}
          value={String(cutting)}
          valueTone={cutting > adding ? "down" : null}
          note={t("ticker.holders_of", { count: holders.length })}
        />
      </KpiGrid>
      <Scroll>
        <table className="tk-table">
          <thead>
            <tr>
              <th>{t("ticker.holders_col_fund")}</th>
              <th>{t("ticker.holders_col_stake")}</th>
              <th>{t("ticker.holders_col_move")}</th>
            </tr>
          </thead>
          <tbody>
            {holders.map((h) => {
              const move = moveOf(h);
              return (
                <tr key={h.name}>
                  <td className="tk-holder-name">{h.name}</td>
                  <td>{pct(h.pct_held)}</td>
                  <td className={TONE[move]}>
                    {move === "new" || move === "sold_out"
                      ? t(`ticker.holders_${move}`)
                      : pct(h.change_pct, true)}
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </Scroll>
      {data.sold_out.length ? (
        <Note>
          {t("ticker.holders_sold", {
            names: data.sold_out
              .slice(0, 3)
              .map((h) => h.name)
              .join(", "),
          })}
        </Note>
      ) : null}
      <Note>{t("ticker.holders_foot")}</Note>
    </Card>
  );
}
