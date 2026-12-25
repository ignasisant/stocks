/**
 * The handful of shapes every tab on this page is built from.
 *
 * Bordered cards, TIKR-style KPI tiles with a "?" pill, and one table shared
 * by five tables. They exist because five tabs written five ways drift, and
 * this page is the one where a number formatted loosely turns into a tax
 * figure somebody files.
 */

import { Fragment, type ReactNode } from "react";
import { Link } from "../../shell/router";
import { useT } from "../../shell/i18n";
import { Chip as Pill, Help, Kpi, KpiGrid, toneOf } from "../../ui/Kpi";
import { Segmented as Seg } from "../../ui/Segmented";

export { ShareBar, Signed, Table } from "../../ui/Table";
export type { Column } from "../../ui/Table";

/**
 * The two emphases the catalogs use.
 *
 * A few strings were written for a Markdown renderer — `**{region}**` in the
 * unmodelled-jurisdiction warning, `*savings base*` in the Spanish tax caption
 * — and printed raw they would show their asterisks, so they are parsed here.
 */
function Markup({ text }: { text: string }) {
  const parts = text.split(/(\*\*[^*]+\*\*|\*[^*]+\*)/g);
  return (
    <>
      {parts.map((part, index) => {
        if (part.length > 4 && part.startsWith("**") && part.endsWith("**")) {
          return <strong key={index}>{part.slice(2, -2)}</strong>;
        }
        if (part.length > 2 && part.startsWith("*") && part.endsWith("*")) {
          return <em key={index}>{part.slice(1, -1)}</em>;
        }
        return <Fragment key={index}>{part}</Fragment>;
      })}
    </>
  );
}

/** A translated sentence handed straight to a block: emphasis included. */
const said = (children: ReactNode) =>
  typeof children === "string" ? <Markup text={children} /> : children;

export function Card({
  title,
  sub,
  children,
}: {
  title?: string;
  /** One visible line saying what the card is, under its title. */
  sub?: string;
  children: ReactNode;
}) {
  return (
    <section className="pf-card">
      {title ? <h2>{title}</h2> : null}
      {sub ? <p className="pf-card-sub">{sub}</p> : null}
      {children}
    </section>
  );
}

export function Caption({ children }: { children: ReactNode }) {
  return <p className="pf-caption">{said(children)}</p>;
}

/** A chart's answer in one sentence, above it: what a reader came to learn,
    before the lines that show how. */
export function Lede({ children }: { children: ReactNode }) {
  if (children === null || children === undefined || children === "") return null;
  return <p className="pf-lede">{said(children)}</p>;
}

/** Names without a price history, folded: said once, opened on demand. */
export function MissingPrices({ tickers }: { tickers: string[] }) {
  const t = useT();
  if (!tickers.length) return null;
  return (
    <details className="pf-missing">
      <summary>
        {tickers.length === 1
          ? t("portfolio.missing_prices_one")
          : t("portfolio.missing_prices", { n: tickers.length })}
      </summary>
      <p className="pf-caption">
        {t("portfolio.missing_prices_list", { tickers: tickers.join(", ") })}
      </p>
    </details>
  );
}

export function Warn({ children }: { children: ReactNode }) {
  return <p className="pf-warn">{said(children)}</p>;
}

export function Info({ children }: { children: ReactNode }) {
  return <p className="pf-info">{said(children)}</p>;
}

/** A signed figure as the app's pill, coloured by its own sign. */
export function Chip({
  value,
  text,
  off,
}: {
  value: number | null | undefined;
  /** Null draws nothing — a figure that could not be formatted has no pill. */
  text: string | null;
  off?: boolean;
}) {
  if (text === null) return null;
  // `off` greys a figure that is real but not live — the day change while
  // nothing is trading — without hiding it or dropping its sign.
  return <Pill chip={{ text, tone: off ? "flat" : toneOf(value) }} />;
}

/** A figure that could not be computed reads "n/a" — never 0, never a dash
 *  dressed up as a number. */
export function Figure({ value }: { value: string | null }) {
  const t = useT();
  if (value === null) return <span className="pf-muted">{t("portfolio.na")}</span>;
  return <>{value}</>;
}

export type KpiItem = {
  label: string;
  /** Already formatted, or null when the figure could not be computed. */
  value: string | null;
  help?: string;
  chip?: { text: string; value: number | null; off?: boolean } | null;
  /** One muted line under the figure — or a link out of it. */
  note?: ReactNode;
};

export function Kpis({ items }: { items: KpiItem[] }) {
  const t = useT();
  return (
    <KpiGrid>
      {items.map((item) => (
        <Kpi
          key={item.label}
          label={item.label}
          help={item.help}
          note={item.note}
          value={item.value === null ? t("portfolio.na") : item.value}
          chip={
            item.chip
              ? {
                  text: item.chip.text,
                  tone: item.chip.off ? "flat" : toneOf(item.chip.value),
                }
              : null
          }
        />
      ))}
    </KpiGrid>
  );
}

/**
 * The tab's one figure, and the few that explain it.
 *
 * A row of equal tiles says every number matters the same, and on a tab that
 * exists to answer one question that is never true. The focus is drawn at the
 * ticker hero's step; the facts beside it are one tier down, label over value,
 * with a muted note for the estimate or the share that qualifies each.
 */
export function Hero({
  eyebrow,
  help,
  value,
  sub,
  facts,
}: {
  eyebrow: string;
  /** The "?" beside the eyebrow, as on a fact. */
  help?: string;
  /** Already formatted, or null when the figure could not be computed. */
  value: string | null;
  sub?: ReactNode;
  facts: FactItem[];
}) {
  const t = useT();
  return (
    <div className="pf-hero">
      <div className="pf-hero-focus">
        <span className="pf-hero-eyebrow">
          {eyebrow}
          <Help text={help} />
        </span>
        <span className="pf-hero-figure">{value ?? t("portfolio.na")}</span>
        {sub ? <span className="pf-hero-sub">{sub}</span> : null}
      </div>
      <dl className="pf-hero-facts">
        {facts.map((fact) => (
          <div key={fact.label} className="pf-hero-fact">
            <dt>
              <span>{fact.label}</span>
              <Help text={fact.help} />
            </dt>
            <dd>
              <span className="pf-hero-fact-value">
                {fact.value === null ? (
                  <span className="pf-muted">{t("portfolio.na")}</span>
                ) : (
                  fact.value
                )}
              </span>
              {fact.note ? (
                <span className="pf-hero-fact-note">{fact.note}</span>
              ) : null}
            </dd>
          </div>
        ))}
      </dl>
    </div>
  );
}

export type FactItem = {
  label: string;
  /** Formatted text or a coloured figure; null reads "n/a". */
  value: ReactNode | null;
  note?: string | null;
  help?: string;
};

export function Segmented<T extends string>({
  label,
  options,
  value,
  onChange,
  format,
  note,
}: {
  label: string;
  options: readonly T[];
  value: T;
  onChange: (next: T) => void;
  format?: (option: T) => string;
  /** What the choice resolves to, muted beside it: the dates a window spans. */
  note?: ReactNode;
}) {
  return (
    <div className="pf-controls">
      <span className="pf-control-label">{label}</span>
      <Seg
        label={label}
        items={options.map((option) => ({
          id: option,
          label: format ? format(option) : option,
        }))}
        value={value}
        onPick={onChange}
      />
      {note ? <span className="pf-control-label pf-control-note">{note}</span> : null}
    </div>
  );
}

/**
 * The same choice as a dropdown, for when there are too many of them to sit in
 * a row.
 */
export function Dropdown<T extends string>({
  label,
  options,
  value,
  onChange,
  format,
}: {
  label: string;
  options: readonly T[];
  value: T;
  onChange: (next: T) => void;
  format?: (option: T) => string;
}) {
  return (
    <div className="pf-controls">
      <span className="pf-control-label">{label}</span>
      <select
        className="pf-dropdown"
        aria-label={label}
        value={value}
        onChange={(event) => onChange(event.target.value as T)}
      >
        {options.map((option) => (
          <option key={option} value={option}>
            {format ? format(option) : option}
          </option>
        ))}
      </select>
    </div>
  );
}

/**
 * Nothing to show, and what to do about it.
 *
 * Every empty state says why the tab is blank and, where there is one, points
 * at the single action that fills it — almost always the Import page, because
 * everything here derives from the ledger.
 */
export function Empty({
  title,
  body,
  cta,
}: {
  title: string;
  body: string;
  cta?: { label: string; page: string };
}) {
  return (
    <div className="pf-empty">
      <h2>{title}</h2>
      <p>{body}</p>
      {cta ? (
        <Link className="ag-btn" page={cta.page}>
          {cta.label}
        </Link>
      ) : null}
    </div>
  );
}
