/**
 * The KPI tile, its grid, its chip and its "?" — one shape for every page.
 *
 * Before this file every page drew its own tile: Home on the page ground,
 * Portfolio sunken with an uppercase label, the ticker page two ways, the
 * earnings dialog and the Pulse book two more. Same idea, six looks, so a
 * figure read differently depending on where it was. A page now composes
 * these and styles none of them; `ui.css` is the only place the tile's look
 * is written down.
 *
 * The slots, top to bottom: `label` (+ `help`), `value` (+ `chip` beside it),
 * `note` under it, and `children` for anything the domain adds — a meter, a
 * sparkline. Every slot but the first two is optional, and an empty one takes
 * no room: a chip with no text is not drawn, so a caller hands over whatever
 * `chipFor` returned and never writes the `null` check itself.
 */

import {
  type ReactNode,
  useCallback,
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
} from "react";
import { usePresence } from "../shell/useSheet";
import { useTouchHold } from "../shell/useTouchHold";
import { Count, counted } from "./Count";
import "./ui.css";

/**
 * What a chip or a figure says with colour.
 *
 * `up` / `down` are a signed move; `warn` is the domain's amber band (the
 * fundamentals' "orange"); `flat` is everything that should not be coloured —
 * unknown, zero, or a figure that is real but not live.
 */
export type Tone = "up" | "down" | "warn" | "flat";

export type ChipSpec = { text: string; tone: Tone };

/** Sign of a figure as a tone. `null`, `NaN` and zero are `flat`. */
export function toneOf(value: number | null | undefined): Tone {
  if (value === null || value === undefined || !Number.isFinite(value) || value === 0) {
    return "flat";
  }
  return value > 0 ? "up" : "down";
}

/**
 * A signed figure as a chip, or null when there is nothing to say.
 *
 * `off` greys the chip instead of colouring it by sign: for a figure that is
 * real but not live — outside a session the day change is the last completed
 * one, and colouring it green implies something is moving right now.
 */
export function chipFor(
  value: number | null | undefined,
  text: string | null | undefined,
  off = false,
): ChipSpec | null {
  if (!text || value === null || value === undefined) return null;
  return { text, tone: off ? "flat" : toneOf(value) };
}

/**
 * The domain's band colour (`analysis.fundamentals`: green / orange / red /
 * gray) as a tone, so a verdict chip is coloured by the band the API sends and
 * never by matching on its label.
 */
export function bandTone(band: string | null | undefined): Tone {
  if (band === "green") return "up";
  if (band === "red") return "down";
  if (band === "orange") return "warn";
  return "flat";
}

/** The pill. Draws nothing when handed nothing. */
export function Chip({ chip }: { chip: ChipSpec | null | undefined }) {
  if (!chip || !chip.text) return null;
  return (
    <span className={`ag-chip ag-chip-${chip.tone}`}>
      <Count text={chip.text} />
    </span>
  );
}

/** Breathing room kept between the popover and the viewport edge, in px. */
const HELP_MARGIN = 8;

/**
 * How far to slide a popover sideways so it sits inside the viewport. Positive
 * pushes it right (it overran the left edge), negative pulls it left. When the
 * panel is wider than the room, the left edge wins: the start of a sentence is
 * the part that has to be readable.
 */
export function helpShift(left: number, right: number, viewport: number): number {
  if (left < HELP_MARGIN) return HELP_MARGIN - left;
  if (right > viewport - HELP_MARGIN) {
    return Math.max(viewport - HELP_MARGIN - right, HELP_MARGIN - left);
  }
  return 0;
}

/**
 * The strip a popover can be seen in: the viewport, narrowed by every
 * ancestor that clips its overflow. The app column is narrower than the
 * window when the chat drawer is open or the shell sits in a framed preview,
 * and a panel slid inside the window alone is still cut at the column's edge.
 */
function visibleRoom(el: HTMLElement): { left: number; right: number } {
  let left = 0;
  let right = document.documentElement.clientWidth;
  for (let at = el.parentElement; at; at = at.parentElement) {
    if (getComputedStyle(at).overflowX === "visible") continue;
    const rect = at.getBoundingClientRect();
    left = Math.max(left, rect.left);
    right = Math.min(right, rect.right);
  }
  return { left, right };
}

/** How long a mouse rests on a mark before its popover opens (ms). */
const HOVER_WAIT = 400;
/** How long after one popover closes the next opens at once (ms). */
const WARM_FOR = 300;
/** Until when a popover opens without the wait: a reader who has just read
    one and moves to the next tile is reading, not passing through. */
let warmUntil = 0;

/**
 * The definition marker beside a label.
 *
 * A button, not a native `title`, which a phone cannot show (no hover)
 * — a tap opens the text under the mark, a tap anywhere else or Escape puts it
 * away (`useTouchHold` is the same "touch elsewhere" dismissal the charts
 * use), and a mouse still gets it on hover or keyboard focus. Hover waits
 * `HOVER_WAIT` first, so a pointer crossing a row of tiles does not pop every
 * definition on its way; once one has been read the next opens at once. The
 * panel is
 * measured once it is up and slid back inside the strip it can be seen in
 * (`visibleRoom`), narrowed to fit when that strip is thinner, since a tile's
 * mark can sit at either edge of a 390px screen. The 14px mark keeps its
 * footprint; the finger-sized hit area is a pseudo-element in `ui.css`.
 */
export function Help({ text }: { text: string | null | undefined }) {
  const [pinned, setPinned] = useState(false);
  const [hover, setHoverNow] = useState(false);
  const [shift, setShift] = useState(0);
  const [cap, setCap] = useState<number | undefined>(undefined);
  const wait = useRef<number | undefined>(undefined);
  const wrap = useRef<HTMLSpanElement>(null);
  const panel = useRef<HTMLSpanElement>(null);
  const unpin = useCallback(() => setPinned(false), []);
  useTouchHold(wrap, pinned, unpin);

  const setHover = useCallback((on: boolean) => {
    window.clearTimeout(wait.current);
    setHoverNow((was) => {
      if (was && !on) warmUntil = Date.now() + WARM_FOR;
      return on;
    });
  }, []);
  const hoverSoon = () => {
    window.clearTimeout(wait.current);
    if (Date.now() < warmUntil) return setHover(true);
    wait.current = window.setTimeout(() => setHoverNow(true), HOVER_WAIT);
  };
  useEffect(() => () => window.clearTimeout(wait.current), []);

  const shown = pinned || hover;
  const { mounted, leaving } = usePresence(shown);
  useLayoutEffect(() => {
    if (!shown || !panel.current) return;
    // Measure from the unshifted position, so a re-open never compounds, and
    // take the width from layout: `ag-pop-in` is still scaling the box.
    const el = panel.current;
    const room = visibleRoom(el);
    const fits = room.right - room.left - 2 * HELP_MARGIN;
    const width = Math.min(el.offsetWidth, fits);
    const left = el.getBoundingClientRect().left - shift - room.left;
    setCap(width < el.offsetWidth ? fits : undefined);
    setShift(helpShift(left, left + width, room.right - room.left));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [shown, text]);

  if (!text) return null;
  return (
    <span
      className="ag-kpi-help-wrap"
      ref={wrap}
      onPointerEnter={(event) => event.pointerType === "mouse" && hoverSoon()}
      onPointerLeave={() => setHover(false)}
      onKeyDown={(event) => {
        if (event.key === "Escape") {
          setPinned(false);
          setHover(false);
        }
      }}
    >
      <button
        type="button"
        className="ag-kpi-help"
        aria-expanded={pinned}
        // The text is the name; the popover only draws it, so it is not also
        // a description — a screen reader would read the definition twice.
        aria-label={text}
        onClick={() => setPinned((open) => !open)}
        onFocus={(event) =>
          event.currentTarget.matches(":focus-visible") && setHover(true)
        }
        onBlur={() => setHover(false)}
      >
        ?
      </button>
      {mounted && (
        <span
          className="ag-kpi-help-pop"
          aria-hidden="true"
          data-leaving={leaving ? "" : undefined}
          ref={panel}
          style={{ transform: `translateX(${shift}px)`, maxWidth: cap }}
        >
          {text}
        </span>
      )}
    </span>
  );
}

/**
 * A row of tiles. Rows of two, three, four and six wrap evenly rather than
 * leaving an orphan — `ui.css` counts the tiles actually drawn.
 */
export function KpiGrid({ children }: { children: ReactNode }) {
  return <div className="ag-kpis">{children}</div>;
}

/**
 * The label with its "?" glued to the last word, so a label that just fits
 * never leaves the mark alone on a line of its own.
 */
export function KpiLabel({ label, help }: { label: ReactNode; help?: string | null }) {
  const cut = typeof label === "string" && help ? label.lastIndexOf(" ") : -1;
  if (cut < 0) {
    return (
      <>
        <span className="ag-kpi-label">{label}</span>
        <Help text={help} />
      </>
    );
  }
  const text = label as string;
  return (
    <span className="ag-kpi-label">
      {text.slice(0, cut + 1)}
      <span className="ag-kpi-label-tail">
        {text.slice(cut + 1)}
        <Help text={help} />
      </span>
    </span>
  );
}

export function Kpi({
  label,
  value,
  chip,
  help,
  note,
  noteTone,
  valueTone,
  pressed,
  onPress,
  children,
}: {
  label: ReactNode;
  /** Already formatted. The caller decides what "no figure" reads as. */
  value: ReactNode;
  chip?: ChipSpec | null;
  help?: string | null;
  /** One muted line under the figure — a conversion, a share count. */
  note?: ReactNode;
  noteTone?: Tone | null;
  /** Colour the figure itself — for a P/L that has no chip to carry its sign. */
  valueTone?: Tone | null;
  /** Anything the domain draws under the figure: a meter, a sparkline. */
  children?: ReactNode;
  /**
   * A tile that filters what follows it: drawn as a toggle button, `pressed`
   * while its filter holds. Leave `help` off one — a "?" is a button too, and
   * a button inside a button is two targets in one.
   */
  pressed?: boolean;
  onPress?: () => void;
}) {
  // Inside a button only phrasing content is valid: the slots become spans,
  // which ui.css styles by class, not by tag.
  const Box = onPress ? "span" : "div";
  const body = (
    <>
      <Box className="ag-kpi-head">
        <KpiLabel label={label} help={onPress ? null : help} />
      </Box>
      <Box className="ag-kpi-row">
        <span
          className={valueTone ? `ag-kpi-value ag-tone-${valueTone}` : "ag-kpi-value"}
        >
          {counted(value, true)}
        </span>
        <Chip chip={chip} />
      </Box>
      {note ? (
        <span className={noteTone ? `ag-kpi-note ag-tone-${noteTone}` : "ag-kpi-note"}>
          {note}
        </span>
      ) : null}
      {children}
    </>
  );
  return onPress ? (
    <button
      type="button"
      className="ag-kpi ag-kpi-press"
      aria-pressed={pressed ?? false}
      onClick={onPress}
    >
      {body}
    </button>
  ) : (
    <div className="ag-kpi">{body}</div>
  );
}
