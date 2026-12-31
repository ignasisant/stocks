/**
 * The header's per-ticker actions: favourite, then "More" with alert rules,
 * tag groups, the decision journal and sharing.
 *
 * Every one of these writes to this account's watchlist, and every one of them
 * is an upsert: favouriting or tagging a symbol that is only held — or only
 * searched for — lists it. That is why they go through POST /watchlist rather
 * than PATCH, which answers 404 for precisely the symbols somebody is most
 * likely to be starring.
 *
 * The alert editor asks the server what a rule can ask for (`/alert-types`,
 * from `config.ALERT_FORMS`), so a type added there shows up here without this
 * editor being edited.
 */

import {
  Fragment,
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type FormEvent,
  type KeyboardEvent,
  type ReactNode,
} from "react";
import { createPortal } from "react-dom";
import { Glyph } from "../../ui/Glyph";
import { useLang, useT } from "../../shell/i18n";
import { amount, numeric, typed as asTyped, typedPrice } from "../../shell/numbers";
import { doneOnTicker, wantedOnTicker } from "../../shell/tickerHold";
import { useMobile } from "../../shell/useMobile";
import { usePresence, useSwipeDismiss } from "../../shell/useSheet";
import {
  useTickerJournal,
  type ChecklistLine,
  type JournalEntry,
} from "../../ui/Journal";
import { NumberInput } from "../../ui/NumPad";
import type { RuleQuote } from "../../ui/ruleReading";
import { checklistLines } from "../../ui/holdingReads";
import {
  complete,
  draft,
  duplicateAt,
  payload,
  quickValues,
  quickWindows,
  reading,
  summary,
} from "./alerts";
import {
  follow,
  getAlertTypes,
  getAlerts,
  getEntryFit,
  getTags,
  setAlerts,
} from "./data";
import { useTradeEntry, type TradeDefaults } from "./AddTrade";
import { usePositionRemoval } from "./Removal";
import { useTickerShare } from "./Share";
import type { AlertForm, AlertRule, WatchlistEntry } from "./types";

function TagEditor({
  tags,
  onTags,
}: {
  tags: string[];
  onTags: (next: string[]) => void;
}) {
  const t = useT();
  const [known, setKnown] = useState<string[]>([]);
  const [typed, setTyped] = useState("");

  useEffect(() => {
    getTags()
      .then((body) => setKnown(body.tags))
      .catch(() => undefined);
  }, []);

  const add = (raw: string) => {
    const tag = raw.trim();
    // Case-insensitively already there is already there: the app's multiselect
    // cannot offer a duplicate, and typing one here must not create a second.
    if (!tag || tags.some((one) => one.toLowerCase() === tag.toLowerCase())) {
      setTyped("");
      return;
    }
    onTags([...tags, tag]);
    setTyped("");
  };

  const unused = known.filter(
    (tag) => !tags.some((one) => one.toLowerCase() === tag.toLowerCase()),
  );

  return (
    <div className="tk-editor">
      <p className="tk-editor-label">{t("widgets.tag_groups")}</p>
      {tags.length > 0 ? (
        <p className="tk-chips">
          {tags.map((tag) => (
            <span className="tk-group" key={tag}>
              {tag}
              <button
                type="button"
                className="tk-x"
                aria-label={tag}
                onClick={() => onTags(tags.filter((one) => one !== tag))}
              >
                ×
              </button>
            </span>
          ))}
        </p>
      ) : null}
      <input
        className="tk-field"
        list="tk-tag-options"
        value={typed}
        placeholder={t("widgets.tags_placeholder")}
        onChange={(event) => setTyped(event.target.value)}
        onKeyDown={(event) => {
          if (event.key !== "Enter") return;
          event.preventDefault();
          add(typed);
        }}
        onBlur={() => add(typed)}
      />
      {/* Free-form with suggestions, which is what `accept_new_options` is: the
          account's existing groups are offered, a new one is just typed. */}
      <datalist id="tk-tag-options">
        {unused.map((tag) => (
          <option value={tag} key={tag} />
        ))}
      </datalist>
      <p className="tk-editor-help">{t("widgets.tags_help")}</p>
    </div>
  );
}

type Typed = { value: string; window: string };
const BLANK: Typed = { value: "", window: "" };

/** The form's own defaults as text; a price has none, so its field opens empty. */
function prefill(form: AlertForm): Typed {
  const rule = draft(form);
  const value = form.field ? rule[form.field] : null;
  return {
    value: value ? asTyped(value) : "",
    window: rule.window ? String(rule.window) : "",
  };
}

function AlertEditor({
  ticker,
  price = null,
  rules,
  forms,
  onRules,
}: {
  ticker: string;
  /** The live price, in the unit the alert is checked in; null before a quote. */
  price?: number | null;
  rules: AlertRule[];
  forms: AlertForm[];
  onRules: (next: AlertRule[]) => void;
}) {
  const t = useT();
  const [type, setType] = useState("");
  // The figures as typed, not as numbers: "12," on its way to 12,5 is neither.
  const [typed, setTyped] = useState<Typed>(BLANK);
  // Set by "Add" and cleared by the next edit: the draft then equals the rule
  // it just made, and the line under the button says "added", not "repeat".
  const [added, setAdded] = useState(false);

  // The first form the server sent leads, as the app's selectbox does.
  useEffect(() => {
    const first = forms[0];
    if (type || !first) return;
    setType(first.type);
    setTyped(prefill(first));
  }, [forms, type]);

  const form = forms.find((one) => one.type === type);
  const rule: AlertRule | null = form
    ? {
        type: form.type,
        ...(form.field ? { [form.field]: amount(typed.value) } : {}),
        ...(form.window !== null ? { window: amount(typed.window) } : {}),
      }
    : null;
  const enter = (field: keyof Typed, text: string) => {
    if (!numeric(text)) return;
    setTyped({ ...typed, [field]: text });
    setAdded(false);
  };

  const sent = form && rule ? payload(form, rule) : null;
  const repeat = sent ? duplicateAt(rules, sent) : -1;
  const ready = !!form && !!rule && complete(form, rule) && repeat < 0;

  const add = (event: FormEvent) => {
    event.preventDefault();
    if (!ready || !sent) return;
    onRules([...rules, sent]);
    setAdded(true);
  };

  return (
    <form className="tk-editor" onSubmit={add} noValidate>
      <p className="tk-editor-help">{t("widgets.alerts_caption")}</p>
      {rules.length > 0 ? (
        <ul className="tk-rules">
          {rules.map((one, index) => (
            <li
              key={`${one.type}-${index}`}
              className={index === repeat && !added ? "tk-rule-same" : undefined}
            >
              <span>{summary(one, t)}</span>
              <button
                type="button"
                className="tk-x"
                title={t("widgets.alert_removed")}
                aria-label={t("widgets.alert_removed")}
                onClick={() => {
                  onRules(rules.filter((_, at) => at !== index));
                  setAdded(false);
                }}
              >
                ×
              </button>
            </li>
          ))}
        </ul>
      ) : (
        <p className="tk-editor-help">{t("widgets.alert_none", { ticker })}</p>
      )}

      <p className="tk-editor-label">{t("widgets.alert_type")}</p>
      <select
        className="tk-field"
        aria-label={t("widgets.alert_type")}
        value={type}
        onChange={(event) => {
          const next = forms.find((one) => one.type === event.target.value);
          setType(event.target.value);
          setAdded(false);
          // A fresh draft per type: carrying the last one over would send a
          // price on a rule that reads a percentage.
          setTyped(next ? prefill(next) : BLANK);
        }}
      >
        {forms.map((one) => (
          <option value={one.type} key={one.type}>
            {t(`widgets.alert_t_${one.type}`)}
          </option>
        ))}
      </select>

      {form?.field && rule ? (
        <>
          <p className="tk-editor-label">{t(`widgets.alert_${form.field}`)}</p>
          <NumberInput
            className="tk-field"
            enterKeyHint="done"
            aria-label={t(`widgets.alert_${form.field}`)}
            aria-describedby="tk-alert-reading tk-alert-status"
            placeholder={
              form.field === "price" && price ? typedPrice(price) : undefined
            }
            step={1}
            quick={quickValues(form, price, t)}
            value={typed.value}
            onChange={(event) => enter("value", event.target.value)}
          />
          <p id="tk-alert-reading" className="tk-editor-help tk-alert-reading">
            {reading(rule, price, t)}
          </p>
        </>
      ) : null}
      {form && form.window !== null && rule ? (
        <>
          <p className="tk-editor-label">{t("widgets.alert_window")}</p>
          <NumberInput
            className="tk-field"
            enterKeyHint="done"
            whole
            step={1}
            aria-label={t("widgets.alert_window")}
            quick={quickWindows(form)}
            value={typed.window}
            onChange={(event) => enter("window", event.target.value)}
          />
        </>
      ) : null}

      <button
        type="submit"
        className="tk-add"
        data-pad-label={t("widgets.alert_add_short")}
        disabled={!ready}
      >
        {t("widgets.alert_add")}
      </button>
      {/* Why the button is off, or that it worked: said in place, never as
          a dialog. Always rendered, so a screen reader hears the change. */}
      <p id="tk-alert-status" className="tk-editor-help tk-alert-status" role="status">
        {added
          ? t("widgets.alert_added", { ticker })
          : repeat >= 0
            ? t("widgets.alert_duplicate")
            : ""}
      </p>
    </form>
  );
}

type View = "menu" | "alerts" | "tags";

/** One row of the "More" menu: what it opens, and how many it holds. */
type Row = {
  id: string;
  label: string;
  count?: number;
  pick: () => void;
  /** Destroys something: set apart under its own rule, coloured like it. */
  danger?: boolean;
};

/**
 * "More": the header's overflow, one level under the page. A popover hanging
 * from its trigger on a wide page, a sheet from the foot of a narrow one —
 * portalled to the body there, since `.ag-main` is a size container and the
 * containing block of anything fixed inside it.
 *
 * Alerts and tags are edited in place: the row swaps the menu for its editor
 * under a back button, so the panel is one thing that changes, not a second
 * one stacked on the first.
 */
function MoreMenu({
  rows,
  view,
  onView,
  editor,
}: {
  rows: Row[];
  view: View | null;
  onView: (next: View | null) => void;
  editor: (view: Exclude<View, "menu">) => ReactNode;
}) {
  const t = useT();
  const sheet = useMobile();
  const open = view !== null;
  const presence = usePresence(open);
  // The view it was closed on stays drawn while it leaves.
  const drawn = useRef<View>("menu");
  if (view) drawn.current = view;
  const showing = drawn.current;

  const box = useRef<HTMLDivElement>(null);
  const panel = useRef<HTMLDivElement>(null);
  const toggle = useRef<HTMLButtonElement>(null);
  const back = useRef<HTMLButtonElement>(null);
  const items = useRef<(HTMLButtonElement | null)[]>([]);
  // The row an editor was opened from, focused again on the way back.
  const from = useRef(0);

  const close = useCallback(
    (refocus = false) => {
      onView(null);
      if (refocus) toggle.current?.focus();
    },
    [onView],
  );

  useEffect(() => {
    if (!open) return;
    // Pointerdown, not click, so a row's own handler still runs first.
    const away = (event: PointerEvent) => {
      const target = event.target as Node;
      if (box.current?.contains(target) || panel.current?.contains(target)) return;
      onView(null);
    };
    document.addEventListener("pointerdown", away);
    return () => document.removeEventListener("pointerdown", away);
  }, [open, onView]);

  useEffect(() => {
    if (view === "menu") items.current[from.current]?.focus();
    else if (view) back.current?.focus();
  }, [view]);

  // An editor may scroll, so there only its head drags; the menu drags whole.
  useSwipeDismiss(panel, "y", () => onView(null), {
    enabled: sheet && open,
    handle: showing === "menu" ? undefined : ".tk-more-drag",
  });

  const walk = (event: KeyboardEvent) => {
    if (event.key === "Escape") {
      event.preventDefault();
      close(true);
      return;
    }
    if (showing !== "menu") return;
    if (event.key === "Tab") {
      onView(null);
      return;
    }
    const list = items.current.filter(Boolean) as HTMLButtonElement[];
    const at = list.indexOf(document.activeElement as HTMLButtonElement);
    const next =
      event.key === "ArrowDown"
        ? (at + 1) % list.length
        : event.key === "ArrowUp"
          ? (at - 1 + list.length) % list.length
          : event.key === "Home"
            ? 0
            : event.key === "End"
              ? list.length - 1
              : null;
    if (next === null) return;
    event.preventDefault();
    list[next]?.focus();
  };

  const body =
    showing === "menu" ? (
      <div role="menu" aria-label={t("ticker.more")} className="tk-more-list">
        {rows.map((row, n) => (
          <Fragment key={row.id}>
            {/* Passing the page on is not an edit to the reader's own list,
                and deleting rows from the book is neither. */}
            {row.id === "share" || row.danger ? (
              <div role="separator" className="tk-more-sep" />
            ) : null}
            <button
              ref={(el) => {
                items.current[n] = el;
              }}
              type="button"
              role="menuitem"
              className={row.danger ? "tk-more-item tk-more-danger" : "tk-more-item"}
              onClick={() => {
                from.current = n;
                row.pick();
              }}
            >
              <span>{row.label}</span>
              {row.count ? <span className="tk-more-count">{row.count}</span> : null}
            </button>
          </Fragment>
        ))}
      </div>
    ) : (
      <div role="group" aria-label={t(`widgets.${showing}`)}>
        <div className="tk-more-head tk-more-drag">
          <button
            ref={back}
            type="button"
            className="tk-icon"
            aria-label={t("nav.back")}
            title={t("nav.back")}
            onClick={() => onView("menu")}
          >
            <Glyph name="back" size={18} />
          </button>
          <span className="tk-more-title">{t(`widgets.${showing}`)}</span>
        </div>
        {editor(showing)}
      </div>
    );

  const drawer = presence.mounted ? (
    <div
      ref={panel}
      className={sheet ? "tk-more-sheet" : "tk-more-panel"}
      data-leaving={presence.leaving ? "" : undefined}
      data-view={showing}
      data-pad-host=""
      onKeyDown={walk}
    >
      {sheet ? <span className="tk-grabber tk-more-drag" aria-hidden="true" /> : null}
      {body}
    </div>
  ) : null;

  return (
    <div className="tk-more" ref={box}>
      <button
        ref={toggle}
        type="button"
        className={open ? "tk-icon tk-icon-on" : "tk-icon"}
        aria-haspopup="menu"
        aria-expanded={open}
        aria-label={t("ticker.more")}
        title={t("ticker.more")}
        onClick={() => {
          from.current = 0;
          onView(open ? null : "menu");
        }}
      >
        <Glyph name="more" size={20} />
      </button>
      {sheet && drawer
        ? createPortal(
            <div
              className="tk-more-veil"
              data-leaving={presence.leaving ? "" : undefined}
            >
              {drawer}
            </div>,
            document.body,
          )
        : drawer}
    </div>
  );
}

/**
 * What the reader set on this name, for the price card's line of their own
 * marks (`Yours.tsx`): the alert rules and the journal's entries, with the
 * way into each one's editor here in the header.
 */
export type Mine = {
  rules: AlertRule[];
  entries: JournalEntry[];
  openAlerts: () => void;
  openJournal: () => void;
};

/**
 * The header's actions after "Analyse with AI": the star, which is a state one
 * press flips and so stays in sight, and "More" for the rest — alerts, tags,
 * the decision journal, sharing.
 */
export function Actions({
  ticker,
  name,
  held,
  inBook,
  onBookChanged,
  trade,
  entry,
  onEntry,
  onMine,
  quote = null,
}: {
  ticker: string;
  name: string;
  /** Whether the book holds it: the journal is offered to a holder even empty. */
  held: boolean;
  /** Whether the book has any row under this name, held now or not. */
  inBook: boolean;
  /** The book changed here (a holding removed, or put back): re-ask for it. */
  onBookChanged: () => void;
  /** What a typed trade opens with; null where nothing can be held. */
  trade: TradeDefaults | null;
  /** This ticker's watchlist row, or null when it is not listed yet. */
  entry: WatchlistEntry | null;
  onEntry: (entry: WatchlistEntry) => void;
  /** Told what the reader set here, and again whenever it changes. */
  onMine?: (mine: Mine | null) => void;
  /** The live quote, for the journal panel to read the reader's rules against. */
  quote?: RuleQuote | null;
}) {
  const t = useT();
  const lang = useLang();
  // `t` is a new function each render: the loader reads it through a ref so
  // the checklist is fetched once per name and language, not per render.
  const say = useRef(t);
  say.current = t;
  const checklist = useCallback(async (): Promise<ChecklistLine[] | null> => {
    return checklistLines(await getEntryFit(ticker), say.current, lang);
  }, [ticker, lang]);
  const rulesContext = useMemo(() => ({ quote, checklist }), [quote, checklist]);
  const [rules, setRules] = useState<AlertRule[]>([]);
  const [forms, setForms] = useState<AlertForm[]>([]);
  const [busy, setBusy] = useState(false);
  const [view, setView] = useState<View | null>(null);
  const journal = useTickerJournal(ticker, name, held, rulesContext);
  const sharing = useTickerShare(ticker, name);
  const removal = usePositionRemoval(ticker, inBook, onBookChanged);
  const trading = useTradeEntry(ticker, trade, onBookChanged);

  const favorite = entry?.favorite ?? false;
  const tags = entry?.tags ?? [];

  // Rules belong to the company on screen and the count rides the menu row, so
  // they are fetched on arrival rather than when the editor opens. Only for a
  // listed ticker: rules live on the watchlist row, and the route 404s for
  // one nobody listed — a red line in the console on every other company.
  const listed = entry !== null;
  useEffect(() => {
    setRules([]);
    setView(null);
  }, [ticker]);
  useEffect(() => {
    if (!listed) return;
    let live = true;
    getAlerts(ticker)
      .then((body) => live && setRules(body.alerts))
      .catch(() => undefined);
    return () => {
      live = false;
    };
  }, [ticker, listed]);

  const write = useCallback(
    (fields: { favorite?: boolean; tags?: string[] }) => {
      setBusy(true);
      follow(ticker, fields)
        .then(onEntry)
        .catch(() => undefined)
        .finally(() => setBusy(false));
    },
    [ticker, onEntry],
  );

  // The field table is the same for every ticker and only the editor needs
  // it, so it is fetched once, the first time the editor opens.
  const loadForms = useCallback(() => {
    if (forms.length) return;
    getAlertTypes()
      .then((body) => setForms(body.forms))
      .catch(() => undefined);
  }, [forms.length]);

  const writeAlerts = useCallback(
    (next: AlertRule[]) => {
      const before = rules;
      setRules(next); // optimistic: the list is the only feedback there is
      const save = () =>
        setAlerts(ticker, next)
          .then((body) => setRules(body.alerts))
          .catch(() => setRules(before));
      // A rule on an unlisted ticker lists it first, as `auth.set_alerts` does
      // in the app — the alert routes themselves refuse a ticker they cannot
      // find, and refusing is right for a typed symbol but not for this one.
      if (entry) void save();
      else
        follow(ticker, {})
          .then(onEntry)
          .then(save)
          .catch(() => setRules(before));
    },
    [ticker, rules, entry, onEntry],
  );

  const openJournal = journal.open;
  useEffect(() => {
    onMine?.({
      rules,
      entries: journal.entries,
      openAlerts: () => {
        loadForms();
        setView("alerts");
      },
      openJournal: () => {
        setView(null);
        openJournal();
      },
    });
  }, [onMine, rules, journal.entries, loadForms, openJournal]);
  useEffect(() => () => onMine?.(null), [onMine]);

  // Sent here by a held ticker's menu to do one thing: open it. A trade waits
  // for the quote its form opens with, but not for one that never comes. Cleared
  // a tick later, not at once: an effect run twice must find it both times.
  const { offered, open: openTrade } = trading;
  const [waited, setWaited] = useState(false);
  useEffect(() => {
    setWaited(false);
    const timer = setTimeout(() => setWaited(true), 3000);
    return () => clearTimeout(timer);
  }, [ticker]);
  const quoted = trade?.price != null || waited;
  useEffect(() => {
    const what = wantedOnTicker(ticker);
    if (what === "alerts") {
      loadForms();
      setView("alerts");
    } else if (what === "trade" && offered && quoted) openTrade();
    else return;
    const done = setTimeout(doneOnTicker);
    return () => clearTimeout(done);
  }, [ticker, offered, quoted, openTrade, loadForms]);

  const rows: Row[] = [
    {
      id: "alerts",
      label: t("widgets.alerts"),
      count: rules.length,
      pick: () => {
        loadForms();
        setView("alerts");
      },
    },
    {
      id: "tags",
      label: t("widgets.tags"),
      count: tags.length,
      pick: () => setView("tags"),
    },
  ];
  if (trading.offered)
    rows.push({
      id: "trade",
      label: trading.label,
      pick: () => {
        setView(null);
        trading.open();
      },
    });
  if (journal.label)
    rows.push({
      id: "journal",
      label: journal.label,
      count: journal.count,
      pick: () => {
        setView(null);
        journal.open();
      },
    });
  rows.push({
    id: "share",
    label: t("ticker.share_menu"),
    pick: () => {
      setView(null);
      sharing.share();
    },
  });
  if (removal.offered)
    rows.push({
      id: "remove",
      label: removal.label,
      danger: true,
      pick: () => {
        setView(null);
        removal.open();
      },
    });

  const starLabel = t(favorite ? "widgets.remove_favorite" : "widgets.add_favorite");
  return (
    <>
      <button
        type="button"
        className={favorite ? "tk-icon tk-star tk-star-on" : "tk-icon tk-star"}
        aria-pressed={favorite}
        disabled={busy}
        title={starLabel}
        aria-label={starLabel}
        onClick={() => write({ favorite: !favorite })}
      >
        <Glyph name={favorite ? "star_on" : "star"} size={20} />
      </button>
      <MoreMenu
        rows={rows}
        view={view}
        onView={setView}
        editor={(which) =>
          which === "alerts" ? (
            <AlertEditor
              ticker={ticker}
              price={quote?.price}
              rules={rules}
              forms={forms}
              onRules={writeAlerts}
            />
          ) : (
            <TagEditor tags={tags} onTags={(next) => write({ tags: next })} />
          )
        }
      />
      {journal.panel}
      {sharing.dialog}
      {removal.panel}
      {trading.panel}
    </>
  );
}
