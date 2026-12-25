/**
 * The sortable table and the figures its cells draw: the portfolio's tabs and
 * a book somebody shares read off the same one.
 */

import { useId, useMemo, type ReactNode } from "react";
import { useT } from "../shell/i18n";
import { useKept } from "../shell/viewMemory";
import { toneOf } from "./Kpi";
import { DenseRows, Responsive, StackCards, type DenseSpec } from "./Rows";
import "./table.css";

/** A signed money or percentage cell, coloured by its own sign. */
export function Signed({ value, text }: { value: number | null; text: string | null }) {
  const t = useT();
  if (text === null) return <span className="pf-muted">{t("portfolio.na")}</span>;
  const which = toneOf(value);
  return <span className={which === "flat" ? undefined : `pf-${which}`}>{text}</span>;
}

/**
 * A figure's share of its column, drawn beside it.
 *
 * `share` is 0–1 of the largest magnitude in the column, so the longest bar is
 * the biggest row and the eye finds concentration without reading digits.
 * `signed` centres the track on zero for a figure that can go either way — a
 * cost that beat the mid runs left, in the gain colour. Decorative: the figure
 * beside it carries the number, so the bar is hidden from assistive tech.
 */
export function ShareBar({
  share,
  signed,
  children,
}: {
  share: number | null;
  signed?: boolean;
  children: ReactNode;
}) {
  const size =
    share === null || !Number.isFinite(share) ? 0 : Math.min(Math.abs(share), 1);
  const side = signed && share !== null && share < 0 ? "pf-bar-neg" : "pf-bar-pos";
  return (
    <span className="pf-barcell">
      <span className={signed ? "pf-bar pf-bar-signed" : "pf-bar"} aria-hidden="true">
        <span
          className={`pf-bar-fill ${side}`}
          style={{ inlineSize: `${(signed ? size * 50 : size * 100).toFixed(1)}%` }}
        />
      </span>
      <span className="pf-barcell-figure">{children}</span>
    </span>
  );
}

export type Column<T> = {
  key: string;
  label: string;
  /** Text columns read left, figures read right. */
  left?: boolean;
  /** Omit to make the column unsortable. `null` always sorts last. */
  sort?: (row: T) => number | string | null;
  cell: (row: T) => ReactNode;
};

/**
 * An order the table offers with no column of its own: the percentage of a
 * cell that sorts by its amount. `column` is the header it marks while active.
 */
export type SortOption<T> = {
  key: string;
  label: string;
  sort: (row: T) => number | string | null;
  column?: string;
};

const ISO_DAY = /^\d{4}-\d{2}-\d{2}/;

/**
 * The order as a control above the table: the phone's rows have no header to
 * tap, so without it a list of twenty names reads in one fixed order.
 */
function SortBar({
  options,
  value,
  onChange,
  text,
  dates = false,
}: {
  options: { key: string; label: string }[];
  value: { key: string; desc?: boolean } | null;
  onChange: (next: { key: string; desc: boolean }) => void;
  /** The active order reads words, so its direction is A–Z rather than a size. */
  text: boolean;
  /** A date column sorts as ISO text but reads as newest/oldest, not A–Z. */
  dates?: boolean;
}) {
  const t = useT();
  const id = useId();
  const key = value?.key ?? "";
  const desc = value?.desc ?? true;
  const direction = dates
    ? t(desc ? "portfolio.sort_newest" : "portfolio.sort_oldest")
    : text
      ? t(desc ? "portfolio.sort_za" : "portfolio.sort_az")
      : t(desc ? "portfolio.sort_desc" : "portfolio.sort_asc");
  return (
    <div className="pf-sortbar">
      <label className="pf-control-label" htmlFor={id}>
        {t("portfolio.sort_by")}
      </label>
      <select
        id={id}
        className="pf-dropdown"
        value={key}
        onChange={(event) => onChange({ key: event.target.value, desc })}
      >
        {key ? null : <option value="" disabled hidden />}
        {options.map((option) => (
          <option key={option.key} value={option.key}>
            {option.label}
          </option>
        ))}
      </select>
      {/* The visible words are the button's name; the arrow only echoes them. */}
      <button
        type="button"
        className="pf-sort-dir"
        disabled={!key}
        onClick={() => onChange({ key, desc: !desc })}
      >
        <span aria-hidden="true">{desc ? "↓" : "↑"}</span>
        {direction}
      </button>
    </div>
  );
}

type SortState = { key: string; desc?: boolean };

function isSortState(value: unknown): value is SortState | null {
  if (value === null) return true;
  const sort = value as Partial<SortState> | undefined;
  return (
    typeof sort === "object" &&
    typeof sort.key === "string" &&
    (sort.desc === undefined || typeof sort.desc === "boolean")
  );
}

/**
 * One sortable table for all five tabs.
 *
 * `null` sorts last in both directions on purpose: an unpriced position or an
 * unmeasured spread is not the smallest value, it is the absence of one, and
 * floating it to the top of an ascending sort would read as "cheapest".
 */
export function Table<T>({
  columns,
  rows,
  rowKey,
  initial,
  dense,
  sorts,
  picker,
  id,
}: {
  columns: Column<T>[];
  rows: T[];
  rowKey: (row: T, index: number) => string;
  initial?: { key: string; desc?: boolean };
  /**
   * The name the reader's sort is kept under (`shell/viewMemory`), so the
   * table opens on it again after a visit elsewhere. Without one the sort is
   * the table's own and starts from `initial` every time it mounts.
   */
  id?: string;
  /** Orders beyond the columns', offered only in the sort control. */
  sorts?: SortOption<T>[];
  /**
   * Show the sort control above the column grid too. The phone rendering
   * always has it — its rows carry no header to tap.
   */
  picker?: boolean;
  /**
   * The phone's dense ticker row. Without one the phone gets a card per row,
   * headed by the first column, one line per other column.
   */
  dense?: DenseSpec<T>;
}) {
  const [picked, setSort] = useKept<SortState | null>(
    id ? `table.${id}` : null,
    initial ?? null,
    isSortState,
  );

  const options = useMemo(
    () => [
      ...columns.flatMap((column) =>
        column.sort
          ? [{ key: column.key, label: column.label, sort: column.sort }]
          : [],
      ),
      ...(sorts ?? []),
    ],
    [columns, sorts],
  );
  // A kept sort on a column this table no longer offers is its default.
  const sort =
    picked && !options.some((option) => option.key === picked.key)
      ? (initial ?? null)
      : picked;
  // The header that wears the arrow: an extra order marks the column it reads.
  const marked = sorts?.find((option) => option.key === sort?.key)?.column ?? sort?.key;

  const active = options.find((option) => option.key === sort?.key)?.sort;

  const ordered = useMemo(() => {
    const read = active;
    if (!read) return rows;
    const sign = sort?.desc ? -1 : 1;
    return [...rows].sort((a, b) => {
      const left = read(a);
      const right = read(b);
      if (left === null && right === null) return 0;
      if (left === null) return 1;
      if (right === null) return -1;
      if (typeof left === "string" || typeof right === "string") {
        return sign * String(left).localeCompare(String(right));
      }
      return sign * (left - right);
    });
  }, [active, rows, sort]);

  const toggle = (key: string) =>
    setSort((current) =>
      current?.key === key ? { key, desc: !current.desc } : { key, desc: true },
    );

  const bar =
    options.length > 1 ? (
      <SortBar
        options={options}
        value={sort}
        onChange={setSort}
        text={rows.some((row) => typeof active?.(row) === "string")}
        dates={rows.every((row) => {
          const value = active?.(row);
          return value == null || (typeof value === "string" && ISO_DAY.test(value));
        })}
      />
    ) : null;

  const [head, ...rest] = columns;
  const rendered = dense ? (
    <DenseRows rows={ordered} rowKey={rowKey} spec={dense} />
  ) : (
    <StackCards
      rows={ordered}
      rowKey={rowKey}
      title={head?.cell}
      lines={rest.map((column) => ({ label: column.label, cell: column.cell }))}
    />
  );
  const narrow = (
    <>
      {picker ? null : bar}
      {rendered}
    </>
  );

  const wide = (
    <div className="pf-scroll">
      <table className="pf-table">
        <thead>
          <tr>
            {columns.map((column) => (
              <th
                key={column.key}
                className={[
                  column.left ? "pf-left" : "",
                  column.sort ? "pf-sortable" : "",
                ]
                  .filter(Boolean)
                  .join(" ")}
                onClick={column.sort ? () => toggle(column.key) : undefined}
                aria-sort={
                  marked === column.key
                    ? sort?.desc
                      ? "descending"
                      : "ascending"
                    : undefined
                }
              >
                {column.label}
                {marked === column.key ? (
                  <span className="pf-sort-mark">{sort?.desc ? "▾" : "▴"}</span>
                ) : null}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {ordered.map((row, index) => (
            <tr key={rowKey(row, index)}>
              {columns.map((column) => (
                <td key={column.key} className={column.left ? "pf-left" : undefined}>
                  {column.cell(row)}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );

  return (
    <>
      {picker ? bar : null}
      <Responsive wide={wide} narrow={narrow} />
    </>
  );
}
