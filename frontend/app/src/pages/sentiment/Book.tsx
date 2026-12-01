/**
 * The reader's own half, at length: what this regime does to what they hold.
 *
 * Fixed weights on purpose — this reads what the account owns NOW under the
 * current regime, not how it has performed. The Portfolio page owns that
 * question, and answering it twice in two places is how the two end up
 * disagreeing.
 */

import type { CSSProperties } from "react";

import { Link } from "../../shell/router";
import { useT } from "../../shell/i18n";
import { DownBody } from "./Down";
import { driftChip } from "./Hero";
import { Kpi, KpiGrid, chipFor } from "../../ui/Kpi";
import { fixed, maybe, signedPercent, sectorKey, share, signed } from "./format";
import { splitTilt, topSectors } from "./logic";
import type { BetaDriver, PulseBook, TrendBlock, TrendRow } from "./types";
import { Badge } from "../../ui/Badge";
import { TickerText } from "./TickerText";
import { TickerCell } from "../../shell/tickers";
import { Fold } from "../../ui/Fold";

/**
 * The reader's own half needs the rotation block as well as its own endpoint:
 * `/pulse/book` sends the sector TILT against the benchmark, and the sentence
 * about which of their sectors is leading needs the sectors' own excess
 * returns, which ride on `/pulse/tables`. Absent until that query lands, which
 * is a sentence short rather than a wrong one.
 */
export function Book({
  book,
  rotation,
  onRetry,
}: {
  book: PulseBook;
  rotation: TrendBlock | null;
  onRetry?: () => void;
}) {
  const t = useT();
  const empty =
    book.beta === null &&
    book.usd_share === null &&
    Object.keys(book.currency_weights).length === 0;

  const head = (
    <div className="sn-sec-head">
      <h2 className="sn-sec-t" id="ag-book">
        {t("sentiment.book_title")}
      </h2>
      <Badge tone="brand">{t("sentiment.book_badge")}</Badge>
      <span className="sn-spacer" />
      <span className="sn-mono">{t("sentiment.book_src")}</span>
    </div>
  );

  // A replay that could not be priced is not an empty ledger, and the import
  // invitation below would say it is.
  if (empty && book.unavailable) {
    return (
      <>
        {head}
        <DownBody reason={book.unavailable} onRetry={onRetry} />
      </>
    );
  }

  if (empty) {
    // The hero's right half already carries the full invitation; repeating it
    // here would be the same empty state twice on one screen.
    return (
      <>
        {head}
        <span className="sn-help">{t("sentiment.book_empty")}</span>
        <Link page="import" className="sn-cta">
          {t("sentiment.book_import_cta")}
        </Link>
      </>
    );
  }

  const drag = book.fx_drag;
  const { rows: tilts, unsectored } = splitTilt(book.sector_tilt);
  const reach = Math.max(0.0001, ...tilts.map(([, w]) => Math.abs(w)));
  const notes: string[] = [];
  if (book.bond_correlation !== null) {
    notes.push(
      t("sentiment.book_bond_corr", {
        value: fixed(book.bond_correlation, 2),
        prior: fixed(book.bond_correlation_then, 2),
      }),
    );
  }
  if (drag !== null) {
    notes.push(t("sentiment.fx_note", { value: signedPercent(drag, 2) }));
  }
  if (book.rotation_capture !== null) {
    notes.push(
      t("sentiment.rotation_capture", {
        value: signedPercent(book.rotation_capture, 2),
      }),
    );
  }
  // Which of their largest sectors is beating the index right now. The three
  // come off the book's own split and the month figure off the rotation block,
  // where it is already an excess return over the benchmark — so this reads a
  // sign rather than computing a comparison.
  const names = (rows: TrendRow[]) =>
    rows
      .map((row) => maybe(t, `sentiment.sector_${sectorKey(row.name)}`) ?? row.name)
      .join(", ");
  const { leading, lagging } = topSectors(rotation, book.sector_weights);
  if (leading.length > 0) {
    notes.push(t("sentiment.note_leading", { names: names(leading) }));
  }
  if (lagging.length > 0) {
    notes.push(t("sentiment.note_lagging", { names: names(lagging) }));
  }

  return (
    <>
      <Fold id="pulse-book" head={head}>
        <KpiGrid>
          <Kpi
            label={t("sentiment.beta_equity")}
            value={fixed(book.beta, 2)}
            note={<TickerText text={t("sentiment.beta_equity_help")} />}
            chip={driftChip(t, book.beta_rolling, book.beta_rolling_then)}
          >
            <Drivers drivers={book.beta_drivers} beta={book.beta} />
          </Kpi>
          {/* Duration, credit and emerging markets: the same regression on the
            same EUR-rebased basket, one tile each. The pill is the drift of
            the rolling beta, as on the equity tile — the level alone cannot
            say the book got more rate-sensitive without anyone trading. */}
          {(book.betas ?? []).map((entry) => (
            <Kpi
              key={entry.key}
              label={t(`sentiment.beta_${entry.key}`)}
              value={fixed(entry.beta, 2)}
              note={<TickerText text={t(`sentiment.beta_${entry.key}_help`)} />}
              chip={driftChip(t, entry.rolling, entry.rolling_then)}
            >
              <Drivers drivers={entry.drivers} beta={entry.beta} />
            </Kpi>
          ))}
          <Kpi
            label={t("sentiment.side_corr")}
            value={signed(book.bond_correlation, 2)}
            note={t("sentiment.stock_bond_corr_note")}
            chip={driftChip(t, book.bond_correlation, book.bond_correlation_then)}
          />
          <Kpi
            label={t("sentiment.usd_share")}
            value={share(book.usd_share)}
            note={t("sentiment.usd_share_help")}
            chip={
              drag === null
                ? null
                : chipFor(
                    drag,
                    t("sentiment.fx_pill", { value: signedPercent(drag, 2) }),
                  )
            }
          />
        </KpiGrid>

        {tilts.length > 0 && (
          <div className="sn-tilt">
            <span className="sn-mono">{t("sentiment.col_tilt")}</span>
            <div
              className="sn-tilt-rows"
              style={{ "--sn-tilt-rows": Math.ceil(tilts.length / 2) } as CSSProperties}
            >
              {tilts.map(([name, weight]) => (
                <span className="sn-tilt-row" key={name}>
                  <span className="sn-tilt-name">
                    {maybe(t, `sentiment.sector_${sectorKey(name)}`) ?? name}
                  </span>
                  {/* Neutral ink: an active weight is a position, not a
                    verdict — an underweight in the sector that led is a cost
                    and an underweight in the one that fell is not. The bar
                    only says which side of the index and how far. */}
                  <span className="sn-tilt-bar" aria-hidden="true">
                    <i
                      className={weight < 0 ? "sn-tilt-neg" : "sn-tilt-pos"}
                      style={{ width: `${(Math.abs(weight) / reach) * 50}%` }}
                    />
                  </span>
                  <b>{signed(weight * 100, 1, "pp")}</b>
                </span>
              ))}
            </div>
            {unsectored !== null && (
              <span className="sn-help">
                {t("sentiment.tilt_none", { value: share(unsectored) })}
              </span>
            )}
          </div>
        )}

        {notes.length > 0 && (
          <div className="sn-notes">
            {notes.map((note) => (
              <span className="sn-note" key={note}>
                {note}
              </span>
            ))}
          </div>
        )}
        {/* The weights answered and the betas did not: the tiles already say
          "n/a", and this says why, with the same stamp as every other block
          on the page. */}
        {book.unavailable && <DownBody reason={book.unavailable} onRetry={onRetry} />}
        <p className="sn-caption">{t("sentiment.book_help")}</p>
      </Fold>
    </>
  );
}

/**
 * The holdings that carry a beta: each as a ticker (logo and link) with its
 * share of the figure above. The shares are exact parts of it, so whatever the
 * listed few leave out is the difference, said as "rest" rather than dropped —
 * three names adding to 0.9 under a 1.2 would otherwise read as a mistake.
 */
function Drivers({
  drivers,
  beta,
}: {
  drivers: BetaDriver[] | undefined;
  beta: number | null;
}) {
  const t = useT();
  if (!drivers || drivers.length === 0) return null;
  const listed = drivers.reduce((sum, d) => sum + d.contribution, 0);
  const rest = beta === null ? null : beta - listed;
  return (
    <div className="sn-drivers">
      <span className="sn-drivers-l">{t("sentiment.drivers")}</span>
      <ul className="sn-drivers-list">
        {drivers.map((d) => (
          <li key={d.ticker} className="sn-driver">
            <TickerCell ticker={d.ticker} name={false} />
            <b>{signed(d.contribution, 2)}</b>
          </li>
        ))}
        {rest !== null && Math.abs(rest) >= 0.005 && (
          <li className="sn-driver sn-driver-rest">
            <span>{t("sentiment.drivers_rest")}</span>
            <b>{signed(rest, 2)}</b>
          </li>
        )}
      </ul>
    </div>
  );
}
