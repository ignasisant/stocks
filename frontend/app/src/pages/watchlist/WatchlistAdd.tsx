/**
 * Find a ticker and follow it.
 *
 * The same tiers the top-bar picker searches — this account's list, coins,
 * funds, the SEC company map, worldwide Yahoo — so a symbol is added by
 * picking it, with its real name, rather than spelled from memory into a blank
 * row. `POST /watchlist` is an upsert, so naming the ticker is enough; the
 * groups and the star ride along with it.
 *
 * The search comes first and alone. What an add carries (its groups, the
 * star) shows only once there are results to add, since before then it is a
 * row of controls with nothing to act on.
 */

import { useEffect, useState } from "react";
import { findTickers } from "../../shell/findTickers";
import { useT } from "../../shell/i18n";
import { Skeleton } from "../../shell/Loading";
import { Link } from "../../shell/router";
import { useDebounced } from "../../shell/useDebounced";
import { TickerMark, useTickerProfile } from "../../shell/tickers";
import { ToggleChip } from "../../ui/Toggle";
import { Card, Failure } from "../../ui/Settings";

/** What `POST /watchlist` takes: the ticker plus whatever the reader set. */
export type Added = { ticker: string; name: string; favorite?: true; tags?: string[] };

type Match = { ticker: string; name: string; kind: string; exchange: string };

/**
 * `/search` names its escape-hatch tier `analyze`; the catalog calls that row
 * `kind_raw`, which is the name `search.candidates` gives the same tier.
 */
const KIND_KEY: Record<string, string> = { analyze: "raw" };

/** Catalog names short enough to stand in the row for a missing exchange. */
const SHORT_KINDS = new Set(["crypto", "fund", "sec", "world"]);

/** Two characters, as the hint promises — one letter matches half of Yahoo. */
const MIN_QUERY = 2;

/** One result: mark, symbol over name, where it trades, and its add. */
function ResultRow({
  match,
  already,
  busy,
  onPick,
}: {
  match: Match;
  already: boolean;
  busy: boolean;
  onPick: () => void;
}) {
  const t = useT();
  const profile = useTickerProfile(match.ticker);
  const kind = KIND_KEY[match.kind] ?? match.kind;
  return (
    <li className={already ? "wl-res wl-res-in" : "wl-res"}>
      {/* Every ticker on screen opens its own page: a name not yet known is
          checked there before it is added. The mark's slot is held before
          the logo lands, so the names do not shift. */}
      <Link page="ticker" params={{ ticker: match.ticker }} className="wl-res-tk">
        <span className="wl-mark">
          <TickerMark profile={profile} symbol={match.ticker} />
        </span>
        <span className="wl-tk-t">
          <span className="ag-tick-sym">{match.ticker}</span>
          <span className="wl-tk-n">{match.name || profile?.name}</span>
        </span>
      </Link>
      {/* Where it trades, or which catalog found it. The list's own tier is
          the «Ya en tu lista» beside it, and the escape hatch's sentence is
          too long for the row: both are only the hover text. */}
      <span className="wl-res-k" title={t(`watchlist.kind_${kind}`)}>
        {match.exchange || (SHORT_KINDS.has(kind) ? t(`watchlist.kind_${kind}`) : "")}
      </span>
      {already ? (
        <span className="wl-res-done">{t("watchlist.add_listed")}</span>
      ) : (
        <button
          type="button"
          className="pr-btn"
          disabled={busy}
          aria-label={t("watchlist.add_one", { ticker: match.ticker })}
          onClick={onPick}
        >
          {t("watchlist.add_short")}
        </button>
      )}
    </li>
  );
}

export function WatchlistAdd({
  listed,
  tags,
  onAdd,
  busy,
  failure,
}: {
  listed: ReadonlySet<string>;
  tags: readonly string[];
  /** The upsert body: `ticker` plus whatever the reader actually set. */
  onAdd: (entry: Added) => void;
  busy: boolean;
  failure: string | null;
}) {
  const t = useT();
  const [query, setQuery] = useState("");
  const [into, setInto] = useState<string[]>([]);
  const [newGroup, setNewGroup] = useState("");
  const [star, setStar] = useState(false);
  const [matches, setMatches] = useState<Match[] | null>(null);
  const [searchFailed, setSearchFailed] = useState<string | null>(null);

  const typed = query.trim();
  const term = useDebounced(typed);
  useEffect(() => {
    if (term.length < MIN_QUERY) {
      setMatches(null);
      return;
    }
    let live = true;
    findTickers<Match>(term, { limit: 8 }).then(
      (results) => live && (setMatches(results.matches), setSearchFailed(null)),
      () => live && (setMatches([]), setSearchFailed(t("common.offline"))),
    );
    return () => {
      live = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [term]);

  // A group typed but not yet entered is meant: the tap on «+ Añadir» takes it.
  const pending = newGroup.trim();
  const groupsSent = pending && !into.includes(pending) ? [...into, pending] : into;

  const pick = (match: Match) => {
    // POST is an upsert, and only the fields sent are applied: an empty group
    // list is left out rather than sent, so re-adding a symbol somebody else
    // just listed cannot wipe the groups it already carries.
    onAdd({
      ticker: match.ticker,
      name: match.name,
      ...(star ? { favorite: true } : {}),
      ...(groupsSent.length ? { tags: groupsSent } : {}),
    });
    if (pending) setInto(groupsSent);
    setNewGroup("");
    setQuery("");
    setMatches(null);
  };

  const groups = [...new Set([...tags, ...into])].sort((a, b) =>
    a.toLowerCase().localeCompare(b.toLowerCase()),
  );
  // Only what the debounce has caught up with: a list for "AP" under "APPL".
  const shown = typed.length >= MIN_QUERY && term === typed ? matches : null;
  const first = shown?.find((match) => !listed.has(match.ticker.toUpperCase()));

  return (
    <Card title={t("watchlist.add_title")}>
      <div className="pr-cardbody">
        <input
          className="pr-input pr-input-wide wl-search"
          type="search"
          autoCapitalize="off"
          autoComplete="off"
          autoCorrect="off"
          enterKeyHint="search"
          spellCheck={false}
          aria-label={t("watchlist.add_title")}
          placeholder={t("watchlist.add_placeholder")}
          value={query}
          onChange={(event) => setQuery(event.target.value)}
          onKeyDown={(event) => {
            // Enter takes the first result not already listed.
            if (event.key === "Enter" && first && !busy) pick(first);
          }}
        />

        <Failure message={failure ?? searchFailed} />

        {typed.length < MIN_QUERY ? (
          <p className="pr-hint wl-addhint">{t("watchlist.add_hint")}</p>
        ) : shown?.length === 0 ? (
          <p className="pr-hint wl-addhint">{t("watchlist.add_none")}</p>
        ) : (
          <>
            <div className="wl-opts" role="group" aria-label={t("watchlist.add_opts")}>
              <span className="wl-xl">{t("watchlist.add_opts")}</span>
              <div className="pr-chips">
                {groups.map((tag) => (
                  <ToggleChip
                    key={tag}
                    on={into.includes(tag)}
                    onClick={() =>
                      setInto((current) =>
                        current.includes(tag)
                          ? current.filter((n) => n !== tag)
                          : [...current, tag],
                      )
                    }
                  >
                    {tag}
                  </ToggleChip>
                ))}
                <input
                  className="wl-newg"
                  aria-label={t("watchlist.add_groups")}
                  autoComplete="off"
                  enterKeyHint="done"
                  placeholder={t("watchlist.new_group")}
                  value={newGroup}
                  onChange={(event) => setNewGroup(event.target.value)}
                  onKeyDown={(event) => {
                    if (event.key !== "Enter") return;
                    const name = newGroup.trim();
                    if (!name) return;
                    setInto((current) =>
                      current.includes(name) ? current : [...current, name],
                    );
                    setNewGroup("");
                  }}
                />
                <ToggleChip on={star} onClick={() => setStar(!star)}>
                  <span aria-hidden="true">{star ? "★" : "☆"}</span>
                  {t("watchlist.add_fav")}
                </ToggleChip>
              </div>
            </div>
            {/* The groups above stay up while the matches are out, so the
                rows land where their skeleton was. */}
            {shown === null ? (
              <div className="wl-results">
                <Skeleton shape="list" rows={4} />
              </div>
            ) : (
              <ul className="wl-results">
                {shown.map((match) => (
                  <ResultRow
                    key={match.ticker}
                    match={match}
                    already={listed.has(match.ticker.toUpperCase())}
                    busy={busy}
                    onPick={() => pick(match)}
                  />
                ))}
              </ul>
            )}
          </>
        )}
      </div>
    </Card>
  );
}
