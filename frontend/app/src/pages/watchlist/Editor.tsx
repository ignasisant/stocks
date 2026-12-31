/**
 * The watchlist as a working surface: search to add, filter, and edit in place.
 *
 * Every edit writes as it is made, through the per-entry routes rather than a
 * whole-list save — `PATCH /watchlist/{symbol}` applies only the fields it is
 * sent, so starring a name cannot overwrite its groups and renaming a group
 * cannot drop a holding outside it. The list shows each edit the moment it is
 * made and is re-read behind it: the server's answer is what it settles on,
 * and a refused write is undone on screen.
 *
 * One line per name: star, mark, symbol over the name, the groups it is in,
 * and two actions. What used to sit open on every row — the name box, the
 * shares and cost, the group picker — is behind the row's own «Editar», since
 * a reader opens one row at a time. One filter answers "show me…": all,
 * favourites, what the book holds, a group, or the names in none; the group
 * picked there is also where it is renamed or dissolved.
 *
 * Shares and average cost are still here: the hand-typed position that weights
 * the fallback analytics by value when no ledger has been imported, for a name
 * the book does not hold. `GET /watchlist` reads them back (null for "not
 * set"), so each field shows what is stored before anyone can overwrite it.
 */

import { NumberInput } from "../../ui/NumPad";
import { typed } from "../../shell/numbers";
import { useEffect, useState } from "react";
import type { Query } from "../../shell/useApi";
import { NotSignedIn, get, send } from "../../shell/api";
import { useT } from "../../shell/i18n";
import { Loaded } from "../../shell/Layout";
import { dropDraft, readDraft, writeDraft } from "../../shell/draft";
import { useApi } from "../../shell/useApi";
import { isString, useKept } from "../../shell/viewMemory";
import { WatchlistAdd, type Added } from "./WatchlistAdd";
import { WatchlistShare } from "./WatchlistShare";
import { TickerCell, useTickerProfile } from "../../shell/tickers";
import { ToggleChip } from "../../ui/Toggle";
import { Card, describe, Failure, Prose } from "../../ui/Settings";
import "./watchlist.css";

type Entry = {
  ticker: string;
  name: string;
  favorite: boolean;
  tags: string[];
  /** Null when unset — 0 on disk and "not a position" either way. */
  shares: number | null;
  cost: number | null;
  is_crypto: boolean;
};

export type Listing = { entries: Entry[] };

/** What one `PATCH /watchlist/{symbol}` may change. */
type Patch = Partial<Pick<Entry, "favorite" | "name" | "tags" | "shares" | "cost">>;

/** The entry as the server will read it back after `body`: 0 is "unset", so null. */
function patched(entry: Entry, body: Patch): Entry {
  const next = { ...entry, ...body };
  return { ...next, shares: next.shares || null, cost: next.cost || null };
}

const fresh = (entry: Added): Entry => ({
  ticker: entry.ticker,
  name: entry.name,
  favorite: entry.favorite ?? false,
  tags: entry.tags ?? [],
  shares: null,
  cost: null,
  is_crypto: false,
});

const sameTag = (a: string, b: string) => a.toLowerCase() === b.toLowerCase();
const byName = (a: string, b: string) => a.toLowerCase().localeCompare(b.toLowerCase());

/** What a number field holds, as the text box shows it: empty for unset. */
const asText = (value: number | null) => (value ? typed(value) : "");

/**
 * A number field's text, as the PATCH wants it — or undefined for "unchanged".
 *
 * Empty (or zero) is 0 on the wire, which is what clears the field; a value
 * that does not parse, or is negative, is left unsent rather than guessed at —
 * the server refuses a negative one anyway, as the grid's `min_value` does.
 */
export function parsed(text: string, before: number | null): number | undefined {
  const trimmed = text.trim().replace(",", ".");
  const value = trimmed === "" ? 0 : Number(trimmed);
  if (!Number.isFinite(value) || value < 0) return undefined;
  return value === (before ?? 0) ? undefined : value;
}

/** How long "Added X" / "Removed X" offers its undo. */
const UNDO_MS = 6000;

/**
 * The one filter: `all`, `fav`, `held`, `none` (in no group), or `tag:<name>`.
 * A string rather than a union so a kept group name rides in it.
 */
type Filter = string;
const TAG = "tag:";

/** Whether `entry` is shown under `filter`; `held` is the book's tickers. */
export function passes(entry: Entry, filter: Filter, held: ReadonlySet<string>) {
  if (filter === "fav") return entry.favorite;
  if (filter === "held") return held.has(entry.ticker.toUpperCase());
  if (filter === "none") return entry.tags.length === 0;
  if (filter.startsWith(TAG)) {
    const tag = filter.slice(TAG.length);
    return entry.tags.some((own) => sameTag(own, tag));
  }
  return true;
}

/**
 * The book's names the list does not follow yet, as adds. An emptied list was
 * a search box and nothing else; whoever holds shares already knows the first
 * names they want there. The name is left to the ticker's profile.
 */
export function unfollowed(
  held: ReadonlySet<string>,
  listed: ReadonlySet<string>,
): Added[] {
  return [...held]
    .filter((ticker) => !listed.has(ticker))
    .sort()
    .map((ticker) => ({ ticker, name: "" }));
}

function matches(entry: Entry, needle: string): boolean {
  if (!needle) return true;
  const n = needle.trim().toUpperCase();
  return (
    entry.ticker.toUpperCase().includes(n) ||
    (entry.name ?? "").toUpperCase().includes(n) ||
    entry.tags.some((tag) => tag.toUpperCase().includes(n))
  );
}

/** Favourites first, then the list's own order — the order Home draws them in. */
export const ordered = (entries: Entry[]) => [
  ...entries.filter((e) => e.favorite),
  ...entries.filter((e) => !e.favorite),
];

/**
 * Symbol over name. The list's own name first (what the reader typed, or the
 * one the add carried), else the company's from its profile; nothing when the
 * name is only the symbol again.
 */
function Label({ ticker, name }: { ticker: string; name: string }) {
  const profile = useTickerProfile(ticker);
  const shown = name || profile?.name || "";
  return (
    <span className="wl-tk-t">
      <span className="ag-tick-sym">{ticker}</span>
      {shown && shown.toUpperCase() !== ticker.toUpperCase() && (
        <span className="wl-tk-n">{shown}</span>
      )}
    </span>
  );
}

/** One name: star, mark and name, its groups, and «Editar» / «Quitar». */
function EntryRow({
  entry,
  tags,
  inBook,
  open,
  onOpen,
  onEdit,
  onRemove,
}: {
  entry: Entry;
  tags: readonly string[];
  inBook: boolean;
  open: boolean;
  onOpen: () => void;
  onEdit: (ticker: string, body: Patch) => void;
  onRemove: () => void;
}) {
  const t = useT();
  const editor = `wl-x-${entry.ticker.replace(/[^A-Za-z0-9]/g, "_")}`;
  return (
    <li className={open ? "wl-row wl-open" : "wl-row"}>
      <button
        type="button"
        className={entry.favorite ? "wl-star wl-star-on" : "wl-star"}
        aria-label={t("watchlist.col_favorite")}
        aria-pressed={entry.favorite}
        onClick={() => onEdit(entry.ticker, { favorite: !entry.favorite })}
      >
        {entry.favorite ? "★" : "☆"}
      </button>
      {/* Every ticker on screen opens its own page, with its mark. */}
      <TickerCell ticker={entry.ticker} className="wl-tk">
        <Label ticker={entry.ticker} name={entry.name} />
      </TickerCell>
      <span className="wl-g">
        {inBook && <span className="wl-pill wl-pill-held">{t("watchlist.held")}</span>}
        {entry.tags.map((tag) => (
          <span key={tag} className="wl-pill">
            {tag}
          </span>
        ))}
      </span>
      <span className="wl-act">
        <button
          type="button"
          className="wl-link"
          aria-expanded={open}
          aria-controls={editor}
          onClick={onOpen}
        >
          {t("watchlist.edit")}
          <span className="wl-caret" aria-hidden="true" />
        </button>
        <button type="button" className="wl-link wl-quiet" onClick={onRemove}>
          {t("watchlist.act_remove")}
        </button>
      </span>
      {open && (
        <RowEditor
          id={editor}
          entry={entry}
          tags={tags}
          inBook={inBook}
          onEdit={onEdit}
        />
      )}
    </li>
  );
}

/** Keeps typed text as a draft, or drops it once the field is empty. */
function keepDraft(key: string, text: string) {
  if (text) writeDraft(key, text);
  else dropDraft(key);
}

/** A row opened: its groups, the name it goes by here, and a position off the book. */
function RowEditor({
  id,
  entry,
  tags,
  inBook,
  onEdit,
}: {
  id: string;
  entry: Entry;
  tags: readonly string[];
  inBook: boolean;
  onEdit: (ticker: string, body: Patch) => void;
}) {
  const t = useT();
  // The company's own name, as the placeholder of a name typed over it.
  const profile = useTickerProfile(entry.ticker);
  // Text typed and not yet left is kept per ticker and field, so a reload
  // does not lose it; a field that is left, or that the server rewrites, drops it.
  const draftOf = (field: string) => `watch-draft:${entry.ticker}:${field}`;
  const [name, setName] = useState(
    () => readDraft<string>(draftOf("name")) ?? entry.name,
  );
  const [named, setNamed] = useState(entry.name);
  const [newGroup, setNewGroup] = useState(
    () => readDraft<string>(draftOf("group")) ?? "",
  );
  const [shares, setShares] = useState(
    () => readDraft<string>(draftOf("shares")) ?? asText(entry.shares),
  );
  const [cost, setCost] = useState(
    () => readDraft<string>(draftOf("cost")) ?? asText(entry.cost),
  );
  const [stored, setStored] = useState([entry.shares, entry.cost]);
  if (named !== entry.name) {
    setNamed(entry.name);
    setName(entry.name);
    dropDraft(draftOf("name"));
  }
  // The server's answer replaces what was typed, as the name does: a field
  // that kept its own text after a refused write would show a number nobody
  // stored.
  if (stored[0] !== entry.shares || stored[1] !== entry.cost) {
    setStored([entry.shares, entry.cost]);
    setShares(asText(entry.shares));
    setCost(asText(entry.cost));
    dropDraft(draftOf("shares"));
    dropDraft(draftOf("cost"));
  }
  const commit = (field: "shares" | "cost", text: string) => {
    dropDraft(draftOf(field));
    const value = parsed(text, entry[field]);
    if (value === undefined) {
      // Unparseable or unchanged: put back what is stored.
      if (field === "shares") setShares(asText(entry.shares));
      else setCost(asText(entry.cost));
      return;
    }
    onEdit(entry.ticker, field === "shares" ? { shares: value } : { cost: value });
  };
  const toggleTag = (tag: string) =>
    onEdit(entry.ticker, {
      tags: entry.tags.some((held) => sameTag(held, tag))
        ? entry.tags.filter((held) => !sameTag(held, tag))
        : [...entry.tags, tag],
    });
  const commitGroup = () => {
    const tag = newGroup.trim();
    if (!tag) return;
    dropDraft(draftOf("group"));
    setNewGroup("");
    if (!entry.tags.some((held) => sameTag(held, tag))) toggleTag(tag);
  };
  const known = [...new Set([...tags, ...entry.tags])].sort(byName);
  const blur = (event: React.KeyboardEvent<HTMLInputElement>) => {
    if (event.key === "Enter") event.currentTarget.blur();
  };

  return (
    <div className="wl-x" id={id}>
      <div className="wl-xf">
        <span className="wl-xl">{t("watchlist.col_tags")}</span>
        <div className="pr-chips">
          {known.map((tag) => (
            <ToggleChip
              key={tag}
              on={entry.tags.some((held) => sameTag(held, tag))}
              onClick={() => toggleTag(tag)}
            >
              {tag}
            </ToggleChip>
          ))}
          <input
            className="wl-newg"
            aria-label={t("watchlist.new_group_for", { ticker: entry.ticker })}
            autoComplete="off"
            enterKeyHint="done"
            placeholder={t("watchlist.new_group")}
            value={newGroup}
            onChange={(event) => {
              setNewGroup(event.target.value);
              keepDraft(draftOf("group"), event.target.value);
            }}
            onKeyDown={(event) => event.key === "Enter" && commitGroup()}
            // A name typed and left (a tap elsewhere on a phone) is meant.
            onBlur={commitGroup}
          />
        </div>
      </div>
      <label className="wl-xf">
        <span className="wl-xl">{t("watchlist.own_name")}</span>
        <input
          className="pr-input pr-input-sm wl-own"
          autoComplete="off"
          enterKeyHint="done"
          placeholder={profile?.name || entry.ticker}
          value={name}
          onChange={(event) => {
            setName(event.target.value);
            keepDraft(draftOf("name"), event.target.value);
          }}
          onBlur={() => {
            dropDraft(draftOf("name"));
            if (name !== entry.name) onEdit(entry.ticker, { name });
          }}
          onKeyDown={blur}
        />
      </label>
      {inBook ? (
        <div className="wl-xf">
          <span className="wl-xl">{t("watchlist.position")}</span>
          <p className="pr-hint wl-xcap">{t("watchlist.position_held")}</p>
        </div>
      ) : (
        <div className="wl-xf">
          <span className="wl-xl">{t("watchlist.off_book")}</span>
          {/* Text boxes with a decimal keyboard rather than type=number: a
              number input swallows a comma decimal ("12,5") into an empty
              value, and half the readers here write decimals that way. */}
          <div className="wl-xin" data-pad-form="">
            <label className="wl-num">
              <NumberInput
                className="pr-input pr-input-sm"
                enterKeyHint="done"
                data-own-amount=""
                placeholder="0"
                value={shares}
                onChange={(event) => {
                  setShares(event.target.value);
                  keepDraft(draftOf("shares"), event.target.value);
                }}
                onBlur={() => commit("shares", shares)}
                onKeyDown={blur}
              />
              <span>{t("watchlist.col_shares")}</span>
            </label>
            <label className="wl-num">
              <NumberInput
                className="pr-input pr-input-sm"
                enterKeyHint="done"
                placeholder="0,00"
                value={cost}
                onChange={(event) => {
                  setCost(event.target.value);
                  keepDraft(draftOf("cost"), event.target.value);
                }}
                onBlur={() => commit("cost", cost)}
                onKeyDown={blur}
              />
              <span>{t("watchlist.col_cost")}</span>
            </label>
          </div>
          <p className="pr-hint wl-xcap">{t("watchlist.off_book_help")}</p>
        </div>
      )}
    </div>
  );
}

/** The picked group's own line: its size, then rename or dissolve it. */
function GroupLine({
  tag,
  count,
  onRename,
  onDissolve,
}: {
  tag: string;
  count: number;
  onRename: (name: string) => void;
  onDissolve: () => void;
}) {
  const t = useT();
  const [mode, setMode] = useState<"idle" | "rename" | "dissolve">("idle");
  const [name, setName] = useState(tag);
  const [was, setWas] = useState(tag);
  if (was !== tag) {
    setWas(tag);
    setName(tag);
    setMode("idle");
  }
  const next = name.trim();
  const rename = () => {
    if (next && next !== tag) onRename(next);
  };

  if (mode === "rename")
    return (
      <div
        className="wl-gline"
        role="group"
        aria-label={t("watchlist.group_rename_apply")}
      >
        <input
          className="pr-input pr-input-sm wl-gname"
          aria-label={t("watchlist.group_rename")}
          autoComplete="off"
          enterKeyHint="done"
          // The reader asked for this field by pressing «Renombrar».
          // eslint-disable-next-line jsx-a11y/no-autofocus
          autoFocus
          value={name}
          onChange={(event) => setName(event.target.value)}
          onKeyDown={(event) => {
            if (event.key === "Enter") rename();
            if (event.key === "Escape") setMode("idle");
          }}
        />
        <button
          type="button"
          className="pr-btn pr-btn-p"
          disabled={!next || next === tag}
          onClick={rename}
        >
          {t("watchlist.group_rename_apply")}
        </button>
        <button type="button" className="wl-link" onClick={() => setMode("idle")}>
          {t("common.cancel")}
        </button>
      </div>
    );
  if (mode === "dissolve")
    return (
      <div
        className="wl-gline wl-gwarn"
        role="group"
        aria-label={t("watchlist.group_delete")}
      >
        <p>
          {t(
            count === 1
              ? "watchlist.group_delete_ask_one"
              : "watchlist.group_delete_ask",
            {
              group: tag,
              n: count,
            },
          )}
        </p>
        <button type="button" className="pr-btn wl-warnbtn" onClick={onDissolve}>
          {t("watchlist.group_delete")}
        </button>
        <button type="button" className="wl-link" onClick={() => setMode("idle")}>
          {t("common.cancel")}
        </button>
      </div>
    );
  return (
    <div className="wl-gline">
      <span className="wl-gsum">
        {t(count === 1 ? "watchlist.group_line_one" : "watchlist.group_line", {
          group: tag,
          n: count,
        })}
      </span>
      <button type="button" className="wl-link" onClick={() => setMode("rename")}>
        {t("watchlist.group_rename")}
      </button>
      <button type="button" className="wl-link" onClick={() => setMode("dissolve")}>
        {t("watchlist.group_delete")}
      </button>
    </div>
  );
}

/** `GET /watchlist/suggestions` — examples for the areas the profile declares. */
type Suggestion = { ticker: string; name: string; tags: string[] };

/**
 * Examples for the focus areas the investor profile names, each with its own
 * «+ Añadir» and one press for all of them.
 *
 * Served, never held here: a list of securities frozen into a bundle goes
 * stale, and a stale list of company names sitting next to somebody's
 * portfolio starts reading as advice. The card's caption says the same thing
 * in the reader's language, and it is not optional decoration.
 *
 * A tile leaves as it is taken — the server filters out anything already on
 * the list, and this filters the same way before the refetch lands — so an
 * account that adds them all never sees the card again.
 */
function Ideas({
  listed,
  version,
  onAdd,
  onAddAll,
}: {
  listed: ReadonlySet<string>;
  /** Bumped after each write, so the server's list is read again. */
  version: number;
  onAdd: (entry: Added) => void;
  onAddAll: (entries: Added[]) => void;
}) {
  const t = useT();
  const query = useApi(
    () => get<{ suggestions: Suggestion[] }>("/watchlist/suggestions"),
    [version],
  );
  if (query.state !== "loaded") return null;
  const rows = query.data.suggestions.filter(
    (row) => !listed.has(row.ticker.toUpperCase()),
  );
  if (rows.length === 0) return null;
  const take = (row: Suggestion): Added => ({
    ticker: row.ticker,
    name: row.name,
    ...(row.tags.length ? { tags: row.tags } : {}),
  });

  return (
    <Card title={t("watchlist.ideas_title")} sub={t("watchlist.ideas_sub")}>
      <div className="pr-cardbody">
        <ul className="wl-ideas">
          {rows.map((row) => (
            <li key={row.ticker}>
              <TickerCell ticker={row.ticker} className="wl-tk">
                <Label ticker={row.ticker} name={row.name} />
              </TickerCell>
              <button
                type="button"
                className="pr-btn"
                aria-label={t("watchlist.add_one", { ticker: row.ticker })}
                onClick={() => onAdd(take(row))}
              >
                {t("watchlist.add_short")}
              </button>
            </li>
          ))}
        </ul>
        {rows.length > 1 && (
          <div className="wl-ideas-f">
            <button
              type="button"
              className="pr-btn pr-btn-p"
              onClick={() => onAddAll(rows.map(take))}
            >
              {t("watchlist.add_all", { n: rows.length })}
            </button>
          </div>
        )}
      </div>
    </Card>
  );
}

type Undo = { kind: "add" | "remove"; entries: Entry[] };

function Editor({ entries, reload }: { entries: Entry[]; reload: () => void }) {
  const t = useT();
  // The list as the reader sees it: the server's, with each write applied
  // the moment it is made — the star lights, the row leaves, the group takes
  // its new name at the press. The list is re-read behind every write, and
  // the server's copy replaces this one when it lands. A refusal puts back
  // the copy from before that write.
  const [held, setHeld] = useState(entries);
  const [source, setSource] = useState(entries);
  if (source !== entries) {
    setSource(entries);
    setHeld(entries);
  }
  // Bumped after every write that lands, so the ideas are re-read with it.
  const [version, setVersion] = useState(0);
  // Only an add holds its control: a second pick while one is on its way
  // would start another request; the row's own controls never wait.
  const [adding, setAdding] = useState(false);
  // Where the last refusal happened, so it is shown under the control that
  // caused it rather than twice on the page.
  const [failure, setFailure] = useState<{
    where: "add" | "list";
    message: string;
  } | null>(null);
  const [needle, setNeedle] = useKept("watchlist.needle", "", isString);
  const [filter, setFilter] = useKept<Filter>("watchlist.filter", "all", isString);
  const [open, setOpen] = useState<string | null>(null);
  // The last add or removal, held for a few seconds so it can be taken back.
  const [undo, setUndo] = useState<Undo | null>(null);
  useEffect(() => {
    if (!undo) return;
    const timer = setTimeout(() => setUndo(null), UNDO_MS);
    return () => clearTimeout(timer);
  }, [undo]);

  // What the book holds, for the «en cartera» pill and its filter. From the
  // ledger alone — no price is read — and nothing at all when it fails.
  const book = useApi(
    () =>
      get<{ positions: { ticker: string; shares: number }[] }>("/portfolio/positions", {
        priced: "false",
      }),
    [],
  );
  const inBook = new Set(
    book.state === "loaded"
      ? book.data.positions
          .filter((p) => p.shares > 0)
          .map((p) => p.ticker.toUpperCase())
      : [],
  );

  const tags = [...new Set(held.flatMap((entry) => entry.tags))].sort(byName);
  const listed = new Set(held.map((entry) => entry.ticker.toUpperCase()));
  const mine = unfollowed(inBook, listed);

  const write = (
    work: Promise<unknown>,
    next: Entry[],
    where: "add" | "list" = "list",
  ) => {
    const before = held;
    setHeld(next);
    setFailure(null);
    if (where === "add") setAdding(true);
    work.then(
      () => {
        if (where === "add") setAdding(false);
        setVersion((n) => n + 1);
        reload();
      },
      (error: unknown) => {
        if (where === "add") setAdding(false);
        setHeld(before);
        setUndo(null);
        if (error instanceof NotSignedIn) {
          reload();
          return;
        }
        setFailure({ where, message: describe(error, t("common.offline")) });
      },
    );
  };

  /** One request per entry: `POST /watchlist` is an upsert of one, and they
      all write the same file, so in turn rather than at once. */
  const post = (list: Added[]) =>
    list.reduce<Promise<unknown>>(
      (chain, entry) => chain.then(() => send("POST", "/watchlist", entry)),
      Promise.resolve(),
    );
  const add = (list: Added[]) => {
    const news = list.filter((e) => !listed.has(e.ticker.toUpperCase()));
    if (!news.length) return;
    setUndo({ kind: "add", entries: news.map(fresh) });
    write(post(news), [...held, ...news.map(fresh)], "add");
  };
  const remove = (entry: Entry) => {
    if (open === entry.ticker) setOpen(null);
    setUndo({ kind: "remove", entries: [entry] });
    write(
      send("DELETE", `/watchlist/${encodeURIComponent(entry.ticker)}`),
      held.filter((e) => e.ticker !== entry.ticker),
    );
  };
  const takeBack = () => {
    if (!undo) return;
    const { kind, entries: back } = undo;
    setUndo(null);
    if (kind === "add") {
      const gone = new Set(back.map((e) => e.ticker));
      write(
        back.reduce<Promise<unknown>>(
          (chain, e) =>
            chain.then(() =>
              send("DELETE", `/watchlist/${encodeURIComponent(e.ticker)}`),
            ),
          Promise.resolve(),
        ),
        held.filter((e) => !gone.has(e.ticker)),
      );
      return;
    }
    // Put back exactly what the add route takes, then the hand-typed position
    // the add does not carry.
    const entry = back[0]!;
    write(
      send("POST", "/watchlist", {
        ticker: entry.ticker,
        name: entry.name,
        favorite: entry.favorite,
        tags: entry.tags,
      }).then(() =>
        entry.shares || entry.cost
          ? send("PATCH", `/watchlist/${encodeURIComponent(entry.ticker)}`, {
              shares: entry.shares ?? 0,
              cost: entry.cost ?? 0,
            })
          : undefined,
      ),
      [...held, entry],
    );
  };
  const retag = (tag: string, name: string | null) =>
    held.map((entry) => ({
      ...entry,
      tags:
        name === null
          ? entry.tags.filter((h) => !sameTag(h, tag))
          : entry.tags.map((h) => (sameTag(h, tag) ? name : h)),
    }));

  const count = (f: Filter) => held.filter((e) => passes(e, f, inBook)).length;
  const chips: { id: Filter; label: string; n: number }[] = [
    { id: "all", label: t("watchlist.f_all"), n: held.length },
    { id: "fav", label: t("watchlist.f_fav"), n: count("fav") },
    { id: "held", label: t("watchlist.f_held"), n: count("held") },
    ...tags.map((tag) => ({ id: TAG + tag, label: tag, n: count(TAG + tag) })),
    { id: "none", label: t("watchlist.g_untagged"), n: count("none") },
  ].filter(
    // "In no group" says nothing until there is a group to be out of.
    (chip) =>
      chip.id === "all" || (chip.n > 0 && (chip.id !== "none" || tags.length > 0)),
  );
  // A kept filter whose chip is gone (the group renamed, the last favourite
  // unstarred) would hide every row behind a chip nobody can press: all.
  const active = chips.find((chip) => chip.id === filter) ? filter : "all";
  const group = active.startsWith(TAG) ? active.slice(TAG.length) : null;
  const rows = ordered(
    held.filter((e) => passes(e, active, inBook) && matches(e, needle)),
  );
  const onEdit = (ticker: string, body: Patch) =>
    write(
      send("PATCH", `/watchlist/${encodeURIComponent(ticker)}`, body),
      held.map((e) => (e.ticker === ticker ? patched(e, body) : e)),
    );

  return (
    <>
      <WatchlistAdd
        listed={listed}
        tags={tags}
        busy={adding}
        failure={failure?.where === "add" ? failure.message : null}
        onAdd={(entry) => add([entry])}
      />

      <Card
        title={t("watchlist.list_title")}
        sub={held.length ? t("watchlist.list_sub") : undefined}
        count={held.length}
      >
        <div className="pr-cardbody">
          {held.length === 0 ? (
            <div className="wl-empty">
              <b>{t("watchlist.empty_title")}</b>
              <p className="pr-hint">{t("watchlist.empty_body")}</p>
              {mine.length > 0 && (
                <button
                  type="button"
                  className="pr-btn pr-btn-p wl-empty-held"
                  disabled={adding}
                  onClick={() => add(mine)}
                >
                  {t(
                    mine.length === 1
                      ? "watchlist.follow_held_one"
                      : "watchlist.follow_held",
                    { n: mine.length },
                  )}
                </button>
              )}
            </div>
          ) : (
            <>
              <div className="wl-bar">
                <input
                  className="pr-input pr-input-sm wl-q"
                  type="search"
                  autoComplete="off"
                  enterKeyHint="search"
                  aria-label={t("watchlist.filter")}
                  placeholder={t("watchlist.filter_ph")}
                  value={needle}
                  onChange={(event) => setNeedle(event.target.value)}
                />
                <div
                  className="pr-chips wl-chips"
                  role="group"
                  aria-label={t("watchlist.filter")}
                >
                  {chips.map((chip) => (
                    <ToggleChip
                      key={chip.id}
                      on={chip.id === active}
                      onClick={() => setFilter(chip.id)}
                    >
                      {chip.id === "fav" && <span aria-hidden="true">★</span>}
                      {chip.label}
                      <span className="wl-n">{chip.n}</span>
                    </ToggleChip>
                  ))}
                </div>
              </div>

              {group !== null && (
                <GroupLine
                  tag={group}
                  count={count(active)}
                  onRename={(name) => {
                    setFilter(TAG + name);
                    write(
                      send("PATCH", `/watchlist/tags/${encodeURIComponent(group)}`, {
                        name,
                      }),
                      retag(group, name),
                    );
                  }}
                  onDissolve={() => {
                    setFilter("all");
                    write(
                      send("DELETE", `/watchlist/tags/${encodeURIComponent(group)}`),
                      retag(group, null),
                    );
                  }}
                />
              )}

              <Failure message={failure?.where === "list" ? failure.message : null} />

              {rows.length === 0 ? (
                <p className="pr-hint wl-nomatch">{t("watchlist.no_match")}</p>
              ) : (
                <ul className="wl-list">
                  {rows.map((entry) => (
                    <EntryRow
                      key={entry.ticker}
                      entry={entry}
                      tags={tags}
                      inBook={inBook.has(entry.ticker.toUpperCase())}
                      open={open === entry.ticker}
                      onOpen={() =>
                        setOpen(open === entry.ticker ? null : entry.ticker)
                      }
                      onEdit={onEdit}
                      onRemove={() => remove(entry)}
                    />
                  ))}
                </ul>
              )}

              <div className="wl-foot">
                <span className="pr-hint">
                  {rows.length === held.length
                    ? t(held.length === 1 ? "watchlist.count_one" : "watchlist.count", {
                        n: held.length,
                      })
                    : t("watchlist.count_of", { n: rows.length, total: held.length })}
                </span>
                <WatchlistShare
                  tickers={rows.map((entry) => entry.ticker)}
                  title={group ?? ""}
                />
                <details className="wl-how">
                  <summary>{t("watchlist.how_open")}</summary>
                  <Prose text={t("watchlist.how")} />
                </details>
              </div>
            </>
          )}
        </div>
      </Card>

      <Ideas
        listed={listed}
        version={version}
        onAdd={(entry) => add([entry])}
        onAddAll={add}
      />

      {undo && (
        <div className="wl-toast" role="status">
          <span>
            {t(undo.kind === "add" ? "watchlist.added_n" : "watchlist.removed", {
              ticker: undo.entries.map((e) => e.ticker).join(", "),
            })}
          </span>
          <button type="button" className="wl-link" onClick={takeBack}>
            {t("watchlist.undo")}
          </button>
        </div>
      )}
    </>
  );
}

/** The watchlist page's body: search, the list, then names to start from. */
export function Watchlist({ query }: { query: Query<Listing> }) {
  return (
    <div className="pr-main wl-page">
      <Loaded query={query}>
        {(data, reload) => <Editor entries={data.entries} reload={reload} />}
      </Loaded>
    </div>
  );
}
