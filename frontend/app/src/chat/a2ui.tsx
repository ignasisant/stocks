/**
 * An A2UI surface (a2ui.org, v0.9), drawn from the server's messages.
 *
 * A surface is data: a flat list of components by id, from a catalog this
 * file carries, bound by JSON Pointer to a data model the inputs write into.
 * Nothing in it runs — a component this catalog does not have draws nothing,
 * text is text, and the only thing a press can do is hand an action back to
 * whoever mounted the surface. That is what lets the server grow a card (a
 * proposal's fields, an import's column mapping, a what-if) without a
 * component written for each.
 *
 * The catalog is `stocks/chat/a2ui.py`'s, which builds every surface the
 * server sends and is held to this one by `tests/test_chat_a2ui.py`: the
 * basic catalog's layout and inputs (`DateTimeInput` as a day), plus the app's own `Metric` (the KPI readout),
 * `Ticker` (a symbol with its logo and its link — every ticker on screen is
 * one), `Chart` (closes the server fetched, drawn as a line: `chart.tsx`) and
 * `Donut` (the book's weights the server summed: `donut.tsx`), `TradeImpact`
 * (a trade being typed, against the parcels held: `tradeImpact`), and a `Slider`
 * and a `ChoicePicker` that send their `action` when the reader lets go of
 * the one or picks from the other. A `number` field takes only digits and
 * one decimal mark.
 */

import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { useLang } from "../shell/i18n";
import { TickerCell } from "../shell/tickers";
import { Kpi, type Tone, toneOf } from "../ui/Kpi";
import { soldAll } from "../ui/dust";
import { ToggleChip, ToggleRow } from "../ui/Toggle";
import { type Line, LineChart } from "./chart";
import { AllocationDonut } from "./donut";
import { moneyIn, percent, shares } from "../shell/format";

type Component = { id: string; component: string } & Record<string, unknown>;

/** One A2UI v0.9 server message. Only the four this drawer reads are typed. */
export type A2uiMessage = {
  version: string;
  createSurface?: { surfaceId: string; catalogId: string; sendDataModel?: boolean };
  updateComponents?: { surfaceId: string; components: Component[] };
  updateDataModel?: { surfaceId: string; path?: string; value: unknown };
  deleteSurface?: { surfaceId: string };
};

/** A press, as A2UI's client-to-server action message carries it. */
export type A2uiAction = {
  name: string;
  surfaceId: string;
  sourceComponentId: string;
  timestamp: string;
  context: Record<string, unknown>;
};

type Data = Record<string, unknown>;

/** JSON Pointer segments, `~1` and `~0` unescaped. "" and "/" are the root. */
const segments = (pointer: string) =>
  pointer
    .split("/")
    .slice(1)
    .filter((part, i, all) => part !== "" || i < all.length - 1)
    .map((part) => part.replace(/~1/g, "/").replace(/~0/g, "~"));

function read(data: unknown, pointer: string): unknown {
  let here: unknown = data;
  for (const key of segments(pointer)) {
    if (here === null || typeof here !== "object") return undefined;
    here = (here as Record<string, unknown>)[key];
  }
  return here;
}

/** `data` with `value` at `pointer`, copied along the way — never mutated. */
function write(data: unknown, pointer: string, value: unknown): unknown {
  const keys = segments(pointer);
  if (!keys.length) return value;
  const [head, ...rest] = keys as [string, ...string[]];
  const here =
    data && typeof data === "object" ? (data as Record<string, unknown>) : {};
  const next = rest.length ? write(here[head], `/${rest.join("/")}`, value) : value;
  return Array.isArray(here)
    ? Object.assign([...here], { [head]: next })
    : { ...here, [head]: next };
}

const isBinding = (value: unknown): value is { path: string } =>
  !!value &&
  typeof value === "object" &&
  typeof (value as { path?: unknown }).path === "string";

/** A dynamic value: a literal, or `{ path }` read from the data model. */
const resolve = (value: unknown, data: Data): unknown =>
  isBinding(value) ? read(data, value.path) : value;

/** An action's context, every binding in it read. One level deep, as A2UI's is. */
const context = (raw: unknown, data: Data): Record<string, unknown> =>
  Object.fromEntries(
    Object.entries((raw as Record<string, unknown>) ?? {}).map(([k, v]) => [
      k,
      resolve(v, data),
    ]),
  );

/** The messages folded into one surface: its id, its parts, its first data. */
function fold(messages: A2uiMessage[]) {
  let surfaceId = "";
  const parts = new Map<string, Component>();
  let data: unknown = {};
  for (const message of messages) {
    if (message.createSurface) surfaceId = message.createSurface.surfaceId;
    for (const part of message.updateComponents?.components ?? [])
      parts.set(part.id, part);
    const update = message.updateDataModel;
    if (update) data = write(data, update.path ?? "", update.value);
    if (message.deleteSurface) parts.clear();
  }
  return { surfaceId, parts, data: (data ?? {}) as Data };
}

type Draw = {
  part: Component;
  data: Data;
  child: (id: string) => ReactNode;
  set: (pointer: string, value: unknown) => void;
  /**
   * Hand an action to the caller, its context read from `data` — or from
   * `next`, when the press that fires it also wrote the value it sends.
   */
  fire: (action: unknown, next?: Data) => void;
  disabled: boolean;
};

const str = (value: unknown) =>
  value === undefined || value === null ? "" : String(value);

/**
 * Whether `text` may stand in a number field while it is typed: digits and one
 * decimal mark, comma or point ("26,51" as a Spanish reader writes it). The
 * server reads either; a letter never gets as far as the data model.
 */
export const numeric = (text: string) => /^\d*(?:[.,]\d*)?$/.test(text);

function Field({ part, data, set, disabled }: Draw) {
  const bound = isBinding(part.value) ? part.value.path : "";
  const number = part.variant === "number";
  if (part.variant === "longText") {
    return (
      <label className="ag-a2ui-field ag-a2ui-long">
        <span>{str(resolve(part.label, data))}</span>
        <textarea
          className="ag-chat-input"
          rows={5}
          value={str(resolve(part.value, data))}
          disabled={disabled || !bound}
          onChange={(event) => bound && set(bound, event.target.value)}
        />
      </label>
    );
  }
  return (
    <label className="ag-a2ui-field">
      <span>{str(resolve(part.label, data))}</span>
      <input
        className="ag-chat-input"
        value={str(resolve(part.value, data))}
        inputMode={number ? "decimal" : "text"}
        disabled={disabled || !bound}
        onChange={(event) => {
          const typed = event.target.value;
          if (bound && (!number || numeric(typed))) set(bound, typed);
        }}
      />
    </label>
  );
}

/** A2UI's `DateTimeInput`, as this catalog uses it: a day, `YYYY-MM-DD`. */
function Day({ part, data, set, disabled }: Draw) {
  const bound = isBinding(part.value) ? part.value.path : "";
  return (
    <label className="ag-a2ui-field">
      {part.label !== undefined && <span>{str(resolve(part.label, data))}</span>}
      <input
        className="ag-chat-input"
        type="date"
        value={str(resolve(part.value, data))}
        disabled={disabled || !bound}
        onChange={(event) => bound && set(bound, event.target.value)}
      />
    </label>
  );
}

type Option = { label: unknown; value: unknown };

/**
 * A choice drawn as a row of chips, one press each: the variant for a few
 * short options the reader flips between, a chart's windows. With an `action`,
 * a press sends it at once — there is nothing to confirm about picking "5Y".
 */
function Chips({ part, data, set, fire, disabled }: Draw) {
  const bound = isBinding(part.value) ? part.value.path : "";
  const options = (Array.isArray(part.options) ? part.options : []) as Option[];
  const picked = str(resolve(part.value, data));
  const label = part.label === undefined ? undefined : str(resolve(part.label, data));
  const row = (
    <ToggleRow className="ag-a2ui-chips" label={label}>
      {options.map((option) => {
        const value = str(option.value);
        return (
          <ToggleChip
            key={value}
            on={value === picked}
            disabled={disabled || !bound}
            onClick={() => {
              if (!bound || value === picked) return;
              set(bound, value);
              if (part.action) fire(part.action, write(data, bound, value) as Data);
            }}
          >
            {str(resolve(option.label, data))}
          </ToggleChip>
        );
      })}
    </ToggleRow>
  );
  // A labelled row is a question (the plan builder's), and a question that
  // is not on screen leaves the reader with three answers to guess at. The
  // group carries the same name, so the visible one is not read twice.
  return label ? (
    <div className="ag-a2ui-field">
      <span aria-hidden="true">{label}</span>
      {row}
    </div>
  ) : (
    row
  );
}

function Picker(draw: Draw) {
  const { part, data, set, disabled } = draw;
  if (part.variant === "chips") return <Chips {...draw} />;
  const bound = isBinding(part.value) ? part.value.path : "";
  const options = (Array.isArray(part.options) ? part.options : []) as Option[];
  return (
    <label className="ag-a2ui-field">
      {part.label !== undefined && <span>{str(resolve(part.label, data))}</span>}
      <select
        className="ag-chat-select"
        value={str(resolve(part.value, data))}
        disabled={disabled || !bound}
        onChange={(event) => bound && set(bound, event.target.value)}
      >
        {options.map((option) => (
          <option key={str(option.value)} value={str(option.value)}>
            {str(resolve(option.label, data))}
          </option>
        ))}
      </select>
    </label>
  );
}

function Range({ part, data, set, fire, disabled }: Draw) {
  const bound = isBinding(part.value) ? part.value.path : "";
  const value = Number(resolve(part.value, data) ?? part.min ?? 0);
  // Sent on release, not on every step of a drag: each one is a server
  // round trip, and the reader is choosing a value, not scrubbing through all
  // of them.
  const commit = () => part.action && fire(part.action);
  return (
    <label className="ag-a2ui-field ag-a2ui-slider">
      {part.label !== undefined && (
        <span>
          {str(resolve(part.label, data))} <strong>{value}</strong>
        </span>
      )}
      <input
        type="range"
        min={Number(part.min)}
        max={Number(part.max)}
        step={part.step === undefined ? 1 : Number(part.step)}
        value={Number.isFinite(value) ? value : 0}
        disabled={disabled || !bound}
        onChange={(event) => bound && set(bound, Number(event.target.value))}
        onPointerUp={commit}
        onKeyUp={commit}
      />
    </label>
  );
}

/** A typed figure ("26,51" or "26.51") as a number, or NaN. */
const typedNumber = (value: unknown) =>
  str(value).trim() ? Number(str(value).replace(",", ".")) : NaN;

/**
 * The units a trade form stands for: the count typed, or else the sum typed
 * at the price ("1.000 € of a fund"), as the server reads it
 * (`tools.trade_args`). NaN while neither reads.
 */
export function typedUnits(quantity: unknown, amount: unknown, price: unknown): number {
  const units = typedNumber(quantity);
  if (units > 0) return units;
  const sum = typedNumber(amount);
  const each = typedNumber(price);
  return sum > 0 && each > 0 ? sum / each : NaN;
}

/**
 * The price a trade form stands for: with units and the sum both typed, the
 * one divided by the other (a broker's statement gives those two), else the
 * price typed — as the server reads it (`tools.trade_args`).
 */
export function typedPrice(quantity: unknown, amount: unknown, price: unknown): number {
  const units = typedNumber(quantity);
  const sum = typedNumber(amount);
  return units > 0 && sum > 0 ? sum / units : typedNumber(price);
}

export type Impact = {
  held: number;
  after: number | null;
  /** A sale: proceeds less the cost of the parcels it takes, oldest first. */
  gain?: { amount: number; ratio: number | null };
  /** A purchase: the average cost per share before and after. */
  avg?: { before: number | null; after: number };
};

/**
 * What a trade does to a position held as `lots` (`[shares, cost per share]`,
 * in the order a sale takes them — FIFO, as the ledger plan prices it): the
 * shares left, and a sale's gain or a purchase's new average cost. Null until
 * the side and a share count are in; `after` null is a sale of more than is
 * held. The price may still be missing: the shares are known without it.
 */
export function tradeImpact(
  trade: string,
  quantity: number,
  price: number,
  lots: [number, number][],
): Impact | null {
  if ((trade !== "buy" && trade !== "sell") || !(quantity > 0)) return null;
  const held = lots.reduce((sum, [q]) => sum + q, 0);
  const cost = lots.reduce((sum, [q, c]) => sum + q * c, 0);
  const priced = price > 0;
  if (trade === "buy") {
    const after = held + quantity;
    return {
      held,
      after,
      ...(priced && {
        avg: {
          before: held > 0 ? cost / held : null,
          after: (cost + quantity * price) / after,
        },
      }),
    };
  }
  // A sale a hair over the position is the sale of what is held (ui/dust.ts).
  const rounded = soldAll(quantity, held, price);
  if (quantity - held > 1e-9 && !rounded) return { held, after: null };
  const sold = rounded ? held : quantity;
  let left = sold;
  let basis = 0;
  for (const [q, c] of lots) {
    const take = Math.min(q, left);
    basis += take * c;
    left -= take;
    if (left <= 1e-9) break;
  }
  // The money received is what was typed, whatever shares it reads as.
  const amount = quantity * price - basis;
  return {
    held,
    after: Math.max(held - sold, 0),
    ...(priced && { gain: { amount, ratio: basis > 0 ? amount / basis : null } }),
  };
}

function TradeFigures({ part, data }: Draw) {
  const lang = useLang();
  const labels = (part.labels ?? {}) as Record<string, string>;
  const lots = resolve(part.lots, data);
  const impact = tradeImpact(
    str(resolve(part.trade, data)),
    typedUnits(
      resolve(part.quantity, data),
      resolve(part.amount, data),
      resolve(part.price, data),
    ),
    typedPrice(
      resolve(part.quantity, data),
      resolve(part.amount, data),
      resolve(part.price, data),
    ),
    Array.isArray(lots) ? (lots as [number, number][]) : [],
  );
  if (!impact) return null;
  const money = moneyIn(lang, str(part.currency) || "EUR");
  const count = (value: number) => shares(value, { lang }) ?? "";
  const { held, after, gain, avg } = impact;
  return (
    <div className="ag-a2ui-row">
      <div>
        <Kpi
          label={labels.held ?? ""}
          value={`${count(held)} → ${after === null ? "—" : count(after)}`}
          valueTone={after === null ? "warn" : null}
          note={
            after === null ? (labels.over ?? "").replace("{held}", count(held)) : null
          }
        />
      </div>
      {gain && (
        <div>
          <Kpi
            label={labels.gain ?? ""}
            value={money(gain.amount, { digits: 2, signed: true })}
            valueTone={toneOf(gain.amount)}
            note={percent(gain.ratio, { lang, signed: true })}
          />
        </div>
      )}
      {avg && (
        <div>
          <Kpi
            label={labels.avg ?? ""}
            value={
              avg.before === null
                ? money(avg.after, { digits: 2 })
                : `${money(avg.before, { digits: 2 })} → ${money(avg.after, { digits: 2 })}`
            }
          />
        </div>
      )}
    </div>
  );
}

const TONES: Tone[] = ["up", "down", "warn", "flat"];

/**
 * What this drawer can draw, by A2UI component name. Anything else is
 * skipped: a surface from a newer server degrades to the parts this one has.
 */
const CATALOG: Record<string, (draw: Draw) => ReactNode> = {
  Column: ({ part, child }) => (
    <div className="ag-a2ui-col">
      {((part.children as string[]) ?? []).map((id) => (
        <div key={id}>{child(id)}</div>
      ))}
    </div>
  ),
  Row: ({ part, child }) => (
    <div className={`ag-a2ui-row ag-a2ui-align-${str(part.align) || "start"}`}>
      {((part.children as string[]) ?? []).map((id) => (
        <div key={id}>{child(id)}</div>
      ))}
    </div>
  ),
  /* A composed box (`draw_layout`): its surface, spacing and accent are token
     names the server checked, drawn as classes whose rules read `--ag-*`. */
  Box: ({ part, child }) => (
    <div
      className={[
        "ag-a2ui-box",
        `ag-a2ui-surface-${str(part.surface) || "page"}`,
        `ag-a2ui-space-${str(part.space) || "md"}`,
        part.accent ? `ag-a2ui-accent-${str(part.accent)}` : "",
        `ag-a2ui-cols-${Number(part.columns) || 1}`,
      ]
        .filter(Boolean)
        .join(" ")}
    >
      {((part.children as string[]) ?? []).map((id) => (
        <div key={id}>{child(id)}</div>
      ))}
    </div>
  ),
  Text: ({ part, data }) => (
    <p
      className={[
        "ag-a2ui-text",
        `ag-a2ui-${str(part.variant) || "body"}`,
        part.color ? `ag-a2ui-color-${str(part.color)}` : "",
      ]
        .filter(Boolean)
        .join(" ")}
    >
      {str(resolve(part.text, data))}
    </p>
  ),
  Divider: () => <hr className="ag-a2ui-divider" />,
  TextField: (draw) => <Field {...draw} />,
  DateTimeInput: (draw) => <Day {...draw} />,
  ChoicePicker: (draw) => <Picker {...draw} />,
  CheckBox: ({ part, data, set, disabled }) => {
    const bound = isBinding(part.value) ? part.value.path : "";
    return (
      <label className="ag-chat-check">
        <input
          type="checkbox"
          checked={!!resolve(part.value, data)}
          disabled={disabled || !bound}
          onChange={(event) => bound && set(bound, event.target.checked)}
        />
        {str(resolve(part.label, data))}
      </label>
    );
  },
  Slider: (draw) => <Range {...draw} />,
  Button: ({ part, data, fire, disabled }) => (
    <button
      type="button"
      className={
        part.variant === "primary" ? "ag-chat-btn ag-chat-btn-on" : "ag-chat-btn"
      }
      disabled={disabled}
      onClick={() => part.action && fire(part.action)}
    >
      {str(resolve(part.text, data))}
    </button>
  ),
  Metric: ({ part, data }) => {
    const tone = str(resolve(part.tone, data)) as Tone;
    return (
      <Kpi
        label={str(resolve(part.label, data))}
        value={str(resolve(part.value, data))}
        valueTone={TONES.includes(tone) ? tone : null}
        note={part.hint === undefined ? null : str(resolve(part.hint, data))}
      />
    );
  },
  Ticker: ({ part, data }) => {
    const symbol = str(resolve(part.symbol, data)).toUpperCase();
    return symbol ? <TickerCell ticker={symbol} /> : null;
  },
  Chart: ({ part, data }) => {
    const series = resolve(part.series, data);
    return Array.isArray(series) && series.length ? (
      <LineChart
        series={series as Line[]}
        rebased={part.mode === "change"}
        label={str(resolve(part.label, data))}
      />
    ) : null;
  },
  // `slices` is one split, or every split keyed by name with `by` naming the
  // one drawn — a chips picker bound to `by` then switches it in place.
  Donut: ({ part, data }) => {
    const groups = resolve(part.slices, data);
    const by = str(resolve(part.by, data));
    const slices = Array.isArray(groups)
      ? groups
      : groups && typeof groups === "object"
        ? (groups as Record<string, unknown>)[by]
        : undefined;
    return Array.isArray(slices) && slices.length ? (
      <AllocationDonut
        slices={slices as { label: string; weight: number }[]}
        label={str(resolve(part.label, data))}
        other={str(resolve(part.other, data))}
        by={Array.isArray(groups) ? undefined : by}
      />
    ) : null;
  },
  TradeImpact: (draw) => <TradeFigures {...draw} />,
};

export function Surface({
  messages,
  onAction,
  onData,
  disabled = false,
}: {
  messages: A2uiMessage[];
  /** A press. Absent: the buttons are drawn and do nothing. */
  onAction?: (action: A2uiAction) => void;
  /** The data model after every edit — what a caller sends back on its own press. */
  onData?: (data: Data) => void;
  /** While the caller is busy with the last press. */
  disabled?: boolean;
}) {
  const folded = useMemo(() => fold(messages), [messages]);
  const [data, setData] = useState<Data>(folded.data);
  // New messages are a new surface (or new data for this one): what the
  // server says replaces what was typed into the last one.
  useEffect(() => setData(folded.data), [folded]);
  const told = useRef(onData);
  told.current = onData;
  useEffect(() => told.current?.(data), [data]);

  const drawing = new Set<string>();
  const child = (id: string): ReactNode => {
    const part = folded.parts.get(id);
    // A part that contains itself would draw forever; A2UI's adjacency list
    // makes that expressible, so it is refused here.
    if (!part || drawing.has(id)) return null;
    const draw = CATALOG[part.component];
    if (!draw) return null;
    drawing.add(id);
    const out = draw({
      part,
      data,
      child,
      disabled,
      set: (pointer, value) => setData((was) => write(was, pointer, value) as Data),
      fire: (action, next) => {
        const event = (action as { event?: { name?: string; context?: unknown } })
          .event;
        if (!event?.name || !onAction) return;
        onAction({
          name: event.name,
          surfaceId: folded.surfaceId,
          sourceComponentId: part.id,
          timestamp: new Date().toISOString(),
          context: context(event.context, next ?? data),
        });
      },
    });
    drawing.delete(id);
    return out;
  };

  return <div className="ag-a2ui">{child("root")}</div>;
}
