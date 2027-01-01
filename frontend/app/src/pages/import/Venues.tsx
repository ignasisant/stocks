/**
 * The codes the search could not place, and what each could be.
 *
 * Such a code imports unpriced: held at cost, no market value, no return. Each
 * is offered the companies its own words find whose closes fit the fills
 * (`Suggest`), and the reader's own search when none is right. The pick is the
 * code's answer for every later price (`POST /import/venue` checks it again).
 *
 * The preview is asked again once, when every code has its answer or the reader
 * goes on: each asking is seconds of prices. The first few codes are looked up
 * on arrival and the rest on a press, because each is a search and a price
 * download per line. "Leave unpriced" writes nothing: the rows import either way.
 *
 * The search itself (`Lines`) is shared with the question of whether a ticker
 * is the right company (`Tickers.tsx`), which offers the same priced lines.
 */

import { useState } from "react";
import type { FormEvent, ReactNode } from "react";
import { ApiError } from "../../shell/api";
import { calendarDay } from "../../shell/dates";
import { useT } from "../../shell/i18n";
import { renew, TickerCell } from "../../shell/tickers";
import { useApi } from "../../shell/useApi";
import { Skeleton } from "../../shell/Loading";
import { Status } from "../../ui/Status";
import { pickVenue, venueOptions } from "./api";
import type { PickSource, Row } from "./api";
import { Glyph } from "./Glyph";
import { useVocabulary } from "./text";
import { ranked, tradedAs, verdict } from "./lines";
import type { Traded } from "./lines";
import { Suggest } from "./Suggest";

/** Codes looked up without being asked. */
const EAGER = 4;

export function Unlisted({
  codes,
  rows,
  onDone,
}: {
  codes: string[];
  /** The preview's importable rows, whose fills a line is checked against. */
  rows: Row[];
  /** Every code answered, or the reader goes on; whether any was placed. */
  onDone: (placed: boolean) => void;
}) {
  const t = useT();
  const [placed, setPlaced] = useState<Record<string, string>>({});
  const asked = codes.flatMap((code) => {
    const traded = tradedAs(rows, code);
    return traded ? [{ code, traded }] : [];
  });
  const place = (code: string, symbol: string) => {
    const next = { ...placed, [code]: symbol };
    setPlaced(next);
    if (asked.every((one) => next[one.code])) onDone(true);
  };
  return (
    <>
      <div className="im-venues">
        {asked.map(({ code, traded }, at) => (
          <Venue
            code={code}
            eager={at < EAGER}
            key={code}
            onPlaced={(symbol) => place(code, symbol)}
            placed={placed[code]}
            traded={traded}
          />
        ))}
      </div>
      <button
        className="ims-go"
        onClick={() => onDone(Object.keys(placed).length > 0)}
        type="button"
      >
        {t("import.rv_go_on")}
      </button>
    </>
  );
}

function Venue({
  code,
  traded,
  eager,
  placed,
  onPlaced,
}: {
  code: string;
  traded: Traded;
  eager: boolean;
  /** The line picked for it, once there is one. */
  placed: string | undefined;
  onPlaced: (symbol: string) => void;
}) {
  const t = useT();
  const vocab = useVocabulary();
  const [way, setWay] = useState<"ask" | "shut" | "left">(eager ? "ask" : "shut");
  const last = traded.fills[0]!;

  if (placed)
    return (
      <div className="im-venue im-venue-placed" role="status">
        <Glyph name="ok" />
        <TickerCell className="im-tick" ticker={placed} />
        <span className="im-fine">{t("import.suggest_placed", { code })}</span>
      </div>
    );

  return (
    <div className="im-venue">
      <div className="im-venue-head">
        <TickerCell className="im-tick" name={false} ticker={code} />
        <span className="im-fine">
          {way === "left"
            ? t("import.venue_left")
            : t("import.suggest_fill", {
                price: vocab.price(last.price, traded.currency),
                day: calendarDay(last.date),
              })}
        </span>
        {way !== "ask" && (
          <button
            className={
              way === "left" ? "im-btn im-btn-text" : "im-btn im-btn-outline im-btn-sm"
            }
            onClick={() => setWay("ask")}
            type="button"
          >
            {t(way === "left" ? "import.venue_undo" : "import.suggest_open")}
          </button>
        )}
      </div>

      {way === "ask" && (
        <Suggest
          code={code}
          label={t("import.venue_query", { code })}
          onUse={async (symbol, source) => {
            await pickVenue(code, traded.currency, traded.fills, symbol, source);
            renew(code);
            onPlaced(symbol);
          }}
          refusal={(symbol) => t("import.venue_refused", { symbol })}
          traded={traded}
          working={(symbol) => t("import.work_venue", { symbol })}
        >
          <button className="ims-quiet" onClick={() => setWay("left")} type="button">
            {t("import.venue_leave")}
          </button>
        </Suggest>
      )}
    </div>
  );
}

export type Picking = {
  /** The search field's name. */
  label: string;
  /** What is said while `onUse` runs, and when the server refuses the line. */
  working: (symbol: string) => string;
  refusal: (symbol: string) => string;
  onUse: (symbol: string, source: PickSource) => Promise<void>;
};

/** Taking a line: the server checks it again, and its refusal is a 409 said in
 *  `refusal`'s words, a 503 as Yahoo's. */
export function usePick({
  working,
  refusal,
  onUse,
}: Pick<Picking, "working" | "refusal" | "onUse">): {
  busy: string | null;
  said: ReactNode;
  clear: () => void;
  use: (symbol: string, source: PickSource) => Promise<void>;
} {
  const t = useT();
  const [busy, setBusy] = useState<string | null>(null);
  const [refused, setRefused] = useState<string | null>(null);
  return {
    busy,
    clear: () => setRefused(null),
    said: busy ? (
      <Status label={working(busy)} />
    ) : refused ? (
      <p className="im-bad" role="alert">
        {refused}
      </p>
    ) : null,
    use: async (symbol, source) => {
      setBusy(symbol);
      setRefused(null);
      try {
        await onUse(symbol, source);
      } catch (error) {
        setRefused(
          error instanceof ApiError && error.status === 409
            ? refusal(symbol)
            : error instanceof ApiError && error.status === 503
              ? t("import.venue_retry")
              : t("common.failed"),
        );
      } finally {
        setBusy(null);
      }
    },
  };
}

/**
 * The lines the reader's own search finds on the venues of the fills' currency,
 * each priced on the day of the latest fill. Only a line that closed near the
 * fills can be used (`usePick`).
 */
export function Lines({
  code,
  traded,
  skip,
  label,
  ...picking
}: Picking & {
  code: string;
  traded: Traded;
  /** A line not to offer: the ticker the rows already carry. */
  skip?: string;
}) {
  const t = useT();
  const vocab = useVocabulary();
  const [query, setQuery] = useState("");
  // null has searched nothing yet; each search is a new ask, even of the
  // same words.
  const [ask, setAsk] = useState<{ query: string; n: number } | null>(null);
  const { busy, said: outcome, clear, use } = usePick(picking);
  const found = useApi(
    async () =>
      ask ? await venueOptions(code, traded.currency, traded.fills, ask.query) : null,
    [ask],
  );

  const search = (event: FormEvent) => {
    event.preventDefault();
    if (!query.trim()) return;
    clear();
    setAsk((prior) => ({ query: query.trim(), n: (prior?.n ?? 0) + 1 }));
  };

  const options = found.state === "loaded" && found.data ? found.data : null;
  const lines = options
    ? ranked(options.options).filter((option) => option.symbol !== skip)
    : [];

  return (
    <div className="im-venue-body">
      <form className="im-venue-search" onSubmit={search} role="search">
        <input
          aria-label={label}
          autoCapitalize="off"
          autoComplete="off"
          autoCorrect="off"
          className="im-input"
          enterKeyHint="search"
          spellCheck={false}
          onChange={(event) => setQuery(event.target.value)}
          placeholder={t("import.venue_query_hint")}
          type="search"
          value={query}
        />
        <button
          className="im-btn im-btn-outline"
          disabled={found.state === "loading"}
          type="submit"
        >
          {t("import.venue_search")}
        </button>
      </form>

      {found.state === "loading" && (
        <Skeleton shape="list" rows={3} label={t("import.work_venues")} />
      )}
      {found.state === "failed" && <p className="im-bad">{t("common.failed")}</p>}

      {ask && options && lines.length === 0 && (
        <p className="im-fine">
          {t("import.venue_nothing", {
            query: ask.query,
            currency: options.currency,
          })}
        </p>
      )}

      {options && lines.length > 0 && (
        <>
          <p className="im-fine">
            {t("import.venue_against", {
              price: vocab.num(options.price, 2),
              day: options.day,
            })}
          </p>
          <ul className="im-venue-list">
            {lines.map((option) => {
              const said = verdict(option);
              return (
                <li className={`im-venue-opt im-venue-${said}`} key={option.symbol}>
                  <TickerCell className="im-tick" name={false} ticker={option.symbol} />
                  <span className="im-venue-name" title={option.name}>
                    {option.name}
                    {option.exchange && (
                      <span className="im-faint"> · {option.exchange}</span>
                    )}
                  </span>
                  <span className="im-venue-close">
                    {option.close === null ? "—" : vocab.num(option.close, 2)}
                  </span>
                  <span className="im-venue-tag">{t(`import.venue_${said}`)}</span>
                  <button
                    className="im-btn im-btn-outline im-btn-sm"
                    disabled={said !== "agrees" || busy !== null}
                    onClick={() => void use(option.symbol, "typed")}
                    type="button"
                  >
                    {t("import.venue_use")}
                  </button>
                </li>
              );
            })}
          </ul>
          {options.throttled && (
            <p className="im-fine">{t("import.venue_throttled")}</p>
          )}
        </>
      )}

      {outcome}
    </div>
  );
}
