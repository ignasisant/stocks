/**
 * The positions of a shared book: heaviest first, in any order the reader
 * picks, with a search and filters over them.
 *
 * The table is the portfolio's own (`ui/Table.tsx`), so somebody else's
 * book reads like one's own: sortable heads on a wide page, a sort control and
 * one row a ticker on a phone. What it offers follows the grant: no returns
 * shared, no "in profit" to filter by and no column to sort on.
 */

import type { SharedBook, SharedPosition } from "../../api.gen";
import { get } from "../../shell/api";
import { DASH, money, percent } from "../../shell/format";
import { maybe, useLang, useT } from "../../shell/i18n";
import { TickerCell, useProfiles } from "../../shell/tickers";
import { useApi } from "../../shell/useApi";
import { useNarrow } from "../../shell/useNarrow";
import { among, isString, useKept } from "../../shell/viewMemory";
import { Segmented } from "../../ui/Segmented";
import { ToggleChip } from "../../ui/Toggle";
import { Chip, toneOf } from "../../ui/Kpi";
import { ShareBar, Signed, Table, type Column } from "../../ui/Table";
import {
  RESULTS,
  filterRows,
  rowsOf,
  sectorsOf,
  weightOf,
  type Result,
  type Row,
} from "./rows";

/** Under this many rows the whole book is on screen: nothing to look for. */
const FIND_MIN = 6;

const isFlag = (value: unknown): value is boolean => typeof value === "boolean";

/** What the reader holds, off the ledger alone. Best effort: without it the
 * page only loses the "also mine" filter. */
function useHeld(): string[] {
  const query = useApi(
    () =>
      get<{ positions: { ticker: string; shares: number }[] }>("/portfolio/positions", {
        priced: "false",
      })
        .then((book) => book.positions.filter((p) => p.shares > 0).map((p) => p.ticker))
        .catch(() => [] as string[]),
    [],
  );
  return query.state === "loaded" ? query.data : [];
}

export function Holdings({ book }: { book: SharedBook }) {
  const t = useT();
  const lang = useLang();
  const narrow = useNarrow();
  const kept = `shared.${book.grant}`;
  // Kept per book: a search typed in one must not empty another.
  const [needle, setNeedle] = useKept(`${kept}.needle`, "", isString);
  const [pickedResult, setResult] = useKept<Result>(
    `${kept}.result`,
    "all",
    among(RESULTS),
  );
  const [pickedSector, setSector] = useKept(`${kept}.sector`, "", isString);
  const [pickedMine, setMine] = useKept(`${kept}.mine`, false, isFlag);

  const held = useHeld();
  const known = useProfiles([...book.positions.map((p) => p.ticker), ...held]);
  const rows = rowsOf(book.positions, held, known);

  const perf = book.facets.performance;
  const amounts = book.positions.some((p) => p.amounts);
  const sectorName = (key: string) => maybe(t, `sentiment.sector_${key}`) ?? key;
  const sectors = sectorsOf(rows);
  const common = rows.filter((row) => row.mine).length;
  const tools = rows.length >= FIND_MIN;

  // A kept filter this book no longer offers is no filter.
  const result = tools && perf ? pickedResult : "all";
  const sector =
    tools && sectors.some((s) => s.key === pickedSector) ? pickedSector : "";
  const mine = tools && common > 0 && pickedMine;
  const search = tools ? needle : "";
  const shown = filterRows(rows, { needle: search, result, sector, mine }, sectorName);
  const narrowed = !!search.trim() || result !== "all" || !!sector || mine;
  const clear = () => {
    setNeedle("");
    setResult("all");
    setSector("");
    setMine(false);
  };

  const pct = (v: number | null | undefined, signed = false) =>
    percent(v, { lang, tight: true, signed });
  const cash = (v: number | null | undefined, signed = false) =>
    money(v, { lang, currency: book.base, signed });
  const move = (v: number | null | undefined) => (
    <Signed value={v ?? null} text={pct(v, true)} />
  );
  const labelled = (key: string, v: number | null | undefined) =>
    v == null ? null : (
      <>
        {t(key)} {move(v)}
      </>
    );
  const heaviest = Math.max(0.0001, ...rows.map((row) => row.weight ?? 0));

  const moves: [string, (row: SharedPosition) => number | null | undefined][] = [
    ["circle.col_total", (row) => row.pnl_pct],
    ["circle.col_day", (row) => row.day_pct],
    ["circle.col_week", (row) => row.week_pct],
    ["circle.col_month", (row) => row.month_pct],
  ];
  const columns: Column<Row>[] = [
    {
      key: "ticker",
      label: t("circle.col_holding"),
      left: true,
      sort: (row) => row.symbol,
      cell: (row) => <TickerCell ticker={row.ticker} />,
    },
    {
      key: "weight",
      label: t("circle.col_weight"),
      sort: (row) => row.weight ?? null,
      cell: (row) => (
        <ShareBar share={row.weight == null ? null : row.weight / heaviest}>
          {pct(row.weight) ?? DASH}
        </ShareBar>
      ),
    },
    ...(perf
      ? moves.map(([label, read]) => ({
          key: label,
          label: t(label),
          sort: (row: Row) => read(row) ?? null,
          cell: (row: Row) => move(read(row)),
        }))
      : []),
    ...(amounts
      ? [
          {
            key: "cost",
            label: t("circle.col_cost"),
            sort: (row: Row) => row.amounts?.cost ?? null,
            cell: (row: Row) => cash(row.amounts?.cost) ?? DASH,
          },
          {
            key: "value",
            label: t("circle.col_value"),
            sort: (row: Row) => row.amounts?.value ?? null,
            cell: (row: Row) => cash(row.amounts?.value) ?? DASH,
          },
          {
            key: "gain",
            label: t("circle.col_gain"),
            sort: (row: Row) => row.amounts?.pnl ?? null,
            cell: (row: Row) => (
              <Signed
                value={row.amounts?.pnl ?? null}
                text={cash(row.amounts?.pnl, true)}
              />
            ),
          },
        ]
      : []),
  ];

  const share = weightOf(shown);
  return (
    <section
      className="sh-holdings"
      aria-label={t("circle.positions", { n: book.count })}
    >
      {tools && (
        <div className="sh-find">
          <input
            type="search"
            className="ag-search-field"
            aria-label={t("circle.find")}
            placeholder={t("circle.find_ph")}
            value={needle}
            // On a phone the keyboard takes the lower half: bring the field
            // up, so what it finds is on screen.
            onFocus={(event) => {
              if (narrow) event.currentTarget.scrollIntoView({ block: "start" });
            }}
            onChange={(event) => setNeedle(event.target.value)}
          />
          {perf && (
            <Segmented
              label={t("circle.result")}
              items={RESULTS.map((id) => ({ id, label: t(`circle.result_${id}`) }))}
              value={result}
              onPick={setResult}
            />
          )}
          {sectors.length > 1 && (
            <select
              className="pf-dropdown"
              aria-label={t("circle.sector")}
              value={sector}
              onChange={(event) => setSector(event.target.value)}
            >
              <option value="">{t("circle.sector_all")}</option>
              {sectors.map((one) => (
                <option key={one.key} value={one.key}>
                  {[sectorName(one.key), pct(one.weight), `(${one.count})`]
                    .filter(Boolean)
                    .join(" ")}
                </option>
              ))}
            </select>
          )}
          {common > 0 && (
            <ToggleChip on={mine} onClick={() => setMine(!mine)}>
              {t("circle.also_mine", { n: common })}
            </ToggleChip>
          )}
        </div>
      )}
      {narrowed && (
        <p className="sh-found" aria-live="polite">
          <span>
            {!shown.length
              ? t("circle.found_none")
              : share === null
                ? t("circle.found_count", { shown: shown.length, total: rows.length })
                : t("circle.found", {
                    shown: shown.length,
                    total: rows.length,
                    pct: pct(share) ?? "",
                  })}
          </span>
          <button type="button" className="pr-btn" onClick={clear}>
            {t("circle.clear")}
          </button>
        </p>
      )}
      {shown.length > 0 && (
        <Table
          id={`${kept}.positions`}
          columns={columns}
          rows={shown}
          rowKey={(row) => row.ticker}
          initial={{ key: "weight", desc: true }}
          picker={tools}
          dense={{
            ticker: (row) => row.ticker,
            names: true,
            wrap: true,
            badge: (row) =>
              row.pnl_pct == null ? null : (
                <Chip
                  chip={{
                    text: pct(row.pnl_pct, true) ?? "",
                    tone: toneOf(row.pnl_pct),
                  }}
                />
              ),
            value: (row) =>
              (amounts ? cash(row.amounts?.value) : pct(row.weight)) ?? DASH,
            delta: (row) => labelled("circle.col_day", row.day_pct),
            sub: (row) => [
              amounts && row.weight != null
                ? `${t("circle.col_weight")} ${pct(row.weight)}`
                : null,
              labelled("circle.col_week", row.week_pct),
              labelled("circle.col_month", row.month_pct),
              row.amounts ? `${t("circle.col_cost")} ${cash(row.amounts.cost)}` : null,
              row.amounts?.pnl == null
                ? null
                : `${t("circle.col_gain")} ${cash(row.amounts.pnl, true)}`,
            ],
          }}
        />
      )}
    </section>
  );
}
