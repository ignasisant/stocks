/**
 * Five seconds: the composite score, the band it is in, how long it has held
 * it — and, beside it, the same regime restated as what it does to the
 * reader's own basket.
 *
 * The two halves arrive from two endpoints and are drawn independently, which
 * is the honest thing to do: the composite needs no account and the personal
 * half needs a ledger replay, so half-loaded is a real state and the layout
 * draws it rather than holding the score back for the slower side.
 */

import { Link } from "../../shell/router";
import { useLang, useT } from "../../shell/i18n";
import { Chip, chipFor, type ChipSpec } from "../../ui/Kpi";
import { DownBody } from "./Down";
import { HeroSpark } from "./Spark";
import { NA, fixed, signedPercent, share, signed } from "./format";
import { BANDS, bandSpan } from "./logic";
import type { Pulse, PulseBook } from "./types";
import { Badge } from "../../ui/Badge";
import { num } from "../../shell/numbers";

/** The bands the catalogs have a pill for. Anything else reads as "no reading". */
const REGIMES = new Set([
  "stress",
  "caution",
  "neutral",
  "appetite",
  "euphoria",
  "unknown",
]);

/** Horizons the score deltas are quoted over, in sessions — the page's own set. */
const WEEK = 5;
const MONTH = 21;

/** One of the hero's three figures: a link down to the card that explains it. */
function Figure({
  label,
  value,
  chip,
}: {
  label: string;
  value: string;
  chip: ChipSpec | null;
}) {
  return (
    <a className="sn-chip-fig" href="#ag-book">
      <small>{label}</small>
      <b>{value}</b>
      <Chip chip={chip} />
    </a>
  );
}

function regimeKey(regime: string): string {
  return REGIMES.has(regime) ? regime : "unknown";
}

/**
 * The "and where it was" pill that rides every personalised figure.
 *
 * A beta of 1.05 is unremarkable; a beta that was 0.82 a quarter ago means the
 * book got materially more market-sensitive without the reader buying
 * anything, because the regime moved under it. So the pill is the drift of the
 * rolling statistic against its own past value — never against the
 * full-window headline beside it, which is a different window and whose
 * difference would not be drift at all.
 */
export function driftChip(
  t: ReturnType<typeof useT>,
  now: number | null,
  then: number | null,
): ChipSpec | null {
  if (now === null || then === null) return null;
  // A 0.02 wobble on a rolling statistic is noise, so the pill stays neutral
  // until the move is big enough to be worth a reader's attention.
  const moved = Math.abs(now - then) >= 0.05;
  return {
    // Both ends of the drift: the headline beside the pill is a longer window,
    // so "3m 0.94" alone reads as a move from 0.94 to the headline.
    text: t("sentiment.drift_pill", { now: num(now, 2), value: num(then, 2) }),
    tone: moved ? "warn" : "flat",
  };
}

/** "13 oct 2026" for the stamp's ISO day; the raw string if it is not one. */
function longDay(iso: string | null | undefined, lang: string): string {
  if (!iso) return NA;
  const [y, m, d] = iso.split("-").map(Number);
  if (!y || !m || !d) return iso;
  return new Intl.DateTimeFormat(lang, { dateStyle: "medium" }).format(
    new Date(y, m - 1, d),
  );
}

/**
 * The composite: score, band, run, its own 90 sessions, and what it is missing.
 *
 * A composite nobody could build (`unavailable`) keeps the kicker and says why
 * instead of drawing a meter parked at "n/a" — a pin with no score under it
 * reads as a market that is neutral, not as a feed that is down.
 */
export function Composite({ pulse, onRetry }: { pulse: Pulse; onRetry?: () => void }) {
  const t = useT();
  const lang = useLang();
  if (pulse.unavailable) {
    return (
      <div className="sn-pulse">
        <div className="sn-kicker">{t("sentiment.kicker_pulse")}</div>
        <DownBody reason={pulse.unavailable} onRetry={onRetry} />
      </div>
    );
  }
  const band = regimeKey(pulse.regime);
  const scores = pulse.history.map((point) => point.score);

  const delta = (ago: number): number | null => {
    if (scores.length <= ago) return null;
    const last = scores[scores.length - 1];
    const before = scores[scores.length - 1 - ago];
    return last === undefined || before === undefined ? null : last - before;
  };
  const deltas: [string, number | null][] = [
    ["week", delta(WEEK)],
    ["month", delta(MONTH)],
  ];

  // The pin sits at the score's own position on the 0-100 track. A score that
  // could not be built parks it mid-scale under an "n/a" headline, on a flat
  // track: at zero it would read as maximum fear, which is a claim nobody made.
  const known = pulse.score !== null;
  const pin = pulse.score === null ? 50 : Math.max(0, Math.min(100, pulse.score));
  const monthAgo = delta(MONTH);
  const ghost =
    known && monthAgo !== null ? Math.max(0, Math.min(100, pin - monthAgo)) : null;

  const lo = scores.length ? Math.min(...scores) : null;
  const hi = scores.length ? Math.max(...scores) : null;

  return (
    <div className="sn-pulse">
      <div className="sn-kicker">{t("sentiment.kicker_pulse")}</div>
      <div className="sn-pulse-head">
        <span className="sn-pulse-score">{known ? fixed(pulse.score, 0) : NA}</span>
        <span className="sn-pulse-band">
          <span className={`sn-pill sn-pill-lg sn-regime-${band}`}>
            {t(`sentiment.regime_${band}`)}
          </span>
          {pulse.run > 0 && (
            <span className="sn-pulse-run">
              {t(
                pulse.run === 1 ? "sentiment.regime_run_one" : "sentiment.regime_run",
                { n: pulse.run },
              )}
            </span>
          )}
        </span>
        <span className="sn-pulse-deltas">
          <span className="sn-pulse-chips">
            {deltas.map(([name, value]) =>
              value === null ? null : (
                <span className="sn-delta" key={name}>
                  <i>{t(`sentiment.h_${name}`)}</i>
                  <b
                    className={value > 0 ? "sn-good" : value < 0 ? "sn-bad" : "sn-flat"}
                  >
                    {signed(value, 1)}
                  </b>
                </span>
              ),
            )}
          </span>
          <span className="sn-mono">{t("sentiment.delta_unit")}</span>
        </span>
      </div>

      {/* Five bands, named under the track, so the needle says WHERE it is and
          not only how far along: 38 is "caution", and the reader can see the
          edge it would have to cross to be neutral. */}
      <div
        className={`sn-meter${known ? "" : " sn-meter-flat"}`}
        role="img"
        aria-label={
          !known
            ? t("sentiment.regime_unknown")
            : ghost === null
              ? t("sentiment.meter_label_plain", {
                  score: fixed(pulse.score, 0),
                  band: t(`sentiment.regime_${band}`),
                })
              : t("sentiment.meter_label", {
                  score: fixed(pulse.score, 0),
                  band: t(`sentiment.regime_${band}`),
                  then: fixed(ghost, 0),
                })
        }
      >
        {known &&
          BANDS.map((entry, i) => (
            <i
              key={entry.key}
              className={`sn-band sn-regime-${entry.key}`}
              style={{ flex: bandSpan(i) }}
            />
          ))}
        {ghost !== null && (
          <div className="sn-meter-ghost" style={{ left: `calc(${ghost}% - 1px)` }} />
        )}
        <div className="sn-meter-pin" style={{ left: `calc(${pin}% - 2.5px)` }} />
      </div>
      <div className="sn-meter-scale" aria-hidden="true">
        {BANDS.map((entry, i) => (
          <span
            key={entry.key}
            style={{ flex: bandSpan(i) }}
            className={known && entry.key === band ? "sn-on" : undefined}
          >
            {t(`sentiment.regime_${entry.key}`)}
          </span>
        ))}
      </div>
      <p className="sn-help">{t("sentiment.pulse_help")}</p>

      {scores.length > 1 && (
        <div className="sn-sparkbox">
          <div className="sn-sparkbox-l">
            <span>{t("sentiment.spark_window", { n: scores.length })}</span>
            <span>
              {t("sentiment.spark_range", {
                lo: fixed(lo, 0),
                hi: fixed(hi, 0),
              })}
            </span>
          </div>
          <HeroSpark points={pulse.history} />
        </div>
      )}

      <span className="sn-mono">
        {t("sentiment.pulse_stamp", {
          date: longDay(pulse.as_of, lang),
          live: pulse.components.length,
          total: pulse.components.length + pulse.missing.length,
        })}
      </span>
    </div>
  );
}

/**
 * The hero's right half: this regime, restated as what it does here.
 *
 * Three figures, chosen because they are the ones a reader can act on — how
 * much of the index's move lands on their basket, whether their bonds are
 * still hedging their equities, and how much of their value is priced in a
 * currency they do not spend. There is no honest version of this panel for an
 * empty ledger, so an empty book says what it would show instead of inventing
 * a beta of 1.00 and a dollar share of zero.
 */
export function Side({
  book,
  regime,
  onRetry,
}: {
  book: PulseBook;
  regime: string;
  onRetry?: () => void;
}) {
  const t = useT();
  const empty =
    book.beta === null &&
    book.usd_share === null &&
    Object.keys(book.currency_weights).length === 0;

  // Empty because the replay could not be priced is not an empty ledger: the
  // invitation to import would be telling a holder they hold nothing.
  if (empty && book.unavailable) {
    return (
      <div className="sn-side">
        <div className="sn-kicker sn-kicker-own">
          {t("sentiment.side_kicker")}
          <span className="sn-spacer" />
          <span className="sn-mono">{t("sentiment.src_book")}</span>
        </div>
        <DownBody reason={book.unavailable} onRetry={onRetry} />
      </div>
    );
  }

  if (empty) {
    return (
      <div className="sn-side">
        <div className="sn-kicker sn-kicker-own">{t("sentiment.side_kicker")}</div>
        <div className="sn-invite">
          <p>{t("sentiment.book_empty")}</p>
          <span className="sn-help">{t("sentiment.book_empty_note")}</span>
          <Link page="import" className="sn-cta">
            {t("sentiment.book_import_cta")}
          </Link>
        </div>
      </div>
    );
  }

  const drag = book.fx_drag;
  return (
    <div className="sn-side">
      <div className="sn-kicker sn-kicker-own">
        {t("sentiment.side_kicker")}
        <Badge tone="brand">{t("sentiment.side_badge")}</Badge>
        <span className="sn-spacer" />
        {/* Where these three figures come from, in the panel that makes the
            page's least checkable claims: a beta and a correlation are two
            series regressed against each other, and a reader who is not told
            which two is being asked to take them. */}
        <span className="sn-mono">{t("sentiment.src_book")}</span>
      </div>
      {/* The sentence is the point of the panel: a number a reader has to
          interpret is a number most readers will not. It needs a stance, and a
          stance needs a beta, so a book with neither gets the rows alone. */}
      {book.stance !== null && (
        <p className="sn-lede">
          {t("sentiment.side_lede", {
            regime: t(`sentiment.regime_${regimeKey(regime)}`),
            stance: t(`sentiment.stance_${book.stance}`),
            beta: fixed(book.beta, 2),
            usd: share(book.usd_share),
          })}
        </p>
      )}
      {/* The three figures that carry the sentence, each a way into the full
          card below where they already live with their explanation — so this
          half states the point once and sends the reader on, instead of
          drawing the book card's tiles a second time. */}
      <div className="sn-chips">
        <Figure
          label={t("sentiment.beta_equity")}
          value={fixed(book.beta, 2)}
          chip={driftChip(t, book.beta_rolling, book.beta_rolling_then)}
        />
        {book.bond_correlation !== null && (
          <Figure
            label={t("sentiment.side_corr")}
            value={signed(book.bond_correlation, 2)}
            chip={driftChip(t, book.bond_correlation, book.bond_correlation_then)}
          />
        )}
        <Figure
          label={t("sentiment.usd_share")}
          value={share(book.usd_share)}
          chip={
            drag === null
              ? null
              : chipFor(drag, t("sentiment.fx_pill", { value: signedPercent(drag, 2) }))
          }
        />
      </div>
      {/* The dollar share survived the outage — it is read off the positions
          — while the beta and the correlation need the index series. Say so
          under the rows rather than letting two "n/a"s explain themselves. */}
      {book.unavailable && <DownBody reason={book.unavailable} onRetry={onRetry} />}
      <a className="sn-more" href="#ag-book">
        {t("sentiment.side_more")}
      </a>
    </div>
  );
}
