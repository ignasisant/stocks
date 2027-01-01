/**
 * Which company a typed row is of: the name, the symbol or the ISIN, and the
 * listing picked from what the app's own search finds. What the reader types is
 * never the ticker, because "Apple" is not one and "SAN" is two.
 */

import { createContext, useContext, useEffect, useId, useState } from "react";
import { findTickers } from "../../shell/findTickers";
import { useT } from "../../shell/i18n";
import { Skeleton } from "../../shell/Loading";
import { TickerMark, useTickerProfile } from "../../shell/tickers";
import { useDebounced } from "../../shell/useDebounced";

type Match = { ticker: string; name: string; kind: string; exchange: string };

/** One letter matches half the market. */
const MIN_QUERY = 2;
const LISTED = 5;

/** A row the search only guessed at ("open ASDFGH") names no listing: a
 *  position cannot be booked under what was typed. */
const listed = (match: Match) => match.kind !== "analyze";

/** The guess stays when it is all there is: the worldwide search may be down,
 *  and "IBE.MC" typed whole is still the reader's own listing. */
function offered(matches: Match[]): Match[] {
  const real = matches.filter(listed);
  return real.length > 0 ? real : matches;
}

/** Where a row lists. The SEC's map names no exchange, and its rows are all
 *  American lines in dollars: said, so "SAN" reads apart from "SAN.MC · Madrid"
 *  beside it. */
function market(t: ReturnType<typeof useT>, match: Match): string {
  if (match.exchange) return match.exchange;
  return match.kind === "sec" ? t("import.rv_company_us") : "";
}

/** The mark of a company in a row that is itself a button. */
export function Mark({ ticker }: { ticker: string }) {
  const profile = useTickerProfile(ticker);
  return (
    <span className="ims-mark">
      <TickerMark profile={profile ?? { logo: null }} symbol={ticker} />
    </span>
  );
}

/** What the statement calls each ticker (`Preview.names`). */
export const Printed = createContext<Record<string, string>>({});

/** The company's name; the statement's own for it, then the symbol, until then. */
export function useCompany(ticker: string): string {
  const profile = useTickerProfile(ticker);
  const printed = useContext(Printed)[ticker];
  return profile?.name || printed || profile?.symbol || ticker;
}

export function CompanyName({ ticker }: { ticker: string }) {
  return <>{useCompany(ticker)}</>;
}

export function Company({
  value,
  onChange,
  hint = "",
  disabled = false,
}: {
  /** The listing picked; "" while none is. */
  value: string;
  /** What to search for on opening: the statement's own name for it. */
  hint?: string;
  onChange: (ticker: string) => void;
  disabled?: boolean;
}) {
  const t = useT();
  const id = useId();
  const [query, setQuery] = useState(hint);
  const [found, setFound] = useState<{ term: string; matches: Match[] | null } | null>(
    null,
  );
  const typed = query.trim();
  const term = useDebounced(typed);
  useEffect(() => {
    if (term.length < MIN_QUERY) return;
    let live = true;
    findTickers<Match>(term, { limit: LISTED + 1 }).then(
      ({ matches }) =>
        live && setFound({ term, matches: offered(matches).slice(0, LISTED) }),
      () => live && setFound({ term, matches: null }),
    );
    return () => {
      live = false;
    };
  }, [term]);

  const pick = (ticker: string) => {
    onChange(ticker);
    setQuery("");
    setFound(null);
  };

  if (value)
    return (
      <div className="ims-field">
        <span className="ims-field-label">{t("import.rv_company")}</span>
        <span className="ims-picked">
          <Mark ticker={value} />
          <span className="ims-row-text">
            <span className="ims-row-title">
              <CompanyName ticker={value} />
            </span>
            <span className="ims-row-sub">{value}</span>
          </span>
          <button
            className="ims-link"
            disabled={disabled}
            onClick={() => onChange("")}
            type="button"
          >
            {t("import.rv_change")}
          </button>
        </span>
      </div>
    );

  // Only what the debounce has caught up with: no list for "AP" under "APPL".
  const shown = typed.length >= MIN_QUERY && found?.term === typed ? found : null;
  return (
    <div className="ims-field">
      <label className="ims-field-label" htmlFor={id}>
        {t("import.rv_company")}
      </label>
      <input
        aria-describedby={`${id}-said`}
        autoCapitalize="off"
        autoComplete="off"
        autoCorrect="off"
        className="ims-input"
        disabled={disabled}
        enterKeyHint="search"
        id={id}
        onChange={(event) => setQuery(event.target.value)}
        onKeyDown={(event) => {
          const first = shown?.matches?.[0];
          if (event.key !== "Enter" || !first) return;
          event.preventDefault();
          pick(first.ticker);
        }}
        placeholder={t("import.rv_company_hint")}
        spellCheck={false}
        type="text"
        value={query}
      />
      <div aria-live="polite" id={`${id}-said`}>
        {typed.length >= MIN_QUERY && !shown && (
          <div className="ims-rows">
            <Skeleton shape="list" rows={3} />
          </div>
        )}
        {shown && !shown.matches && <p className="ims-note">{t("common.offline")}</p>}
        {shown?.matches?.length === 0 && (
          <p className="ims-note">{t("import.rv_company_none")}</p>
        )}
      </div>
      {shown?.matches && shown.matches.length > 0 && (
        <div className="ims-rows">
          {shown.matches.map((match) => (
            <button
              className="ims-row"
              key={match.ticker}
              onClick={() => pick(match.ticker)}
              type="button"
            >
              <Mark ticker={match.ticker} />
              <span className="ims-row-text">
                <span className="ims-row-title">{match.name || match.ticker}</span>
                <span className="ims-row-sub">
                  {[match.ticker, market(t, match)].filter(Boolean).join(" · ")}
                </span>
              </span>
            </button>
          ))}
        </div>
      )}
    </div>
  );
}
