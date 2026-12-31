/**
 * A release card drawn as a spotlight: the page dims, the place that changed
 * stays lit and ringed, and the card points at it. The "what's new" list uses
 * it whenever every card has somewhere visible to point (`aim`); otherwise
 * the plain dialog is the fallback, so a card never loses its words.
 *
 * Placement is plain geometry, re-measured on resize, scroll and when the
 * card's own height changes. A phone docks the card to the edge farthest from
 * the target instead of pointing, so it never covers what it is about.
 */

import {
  type CSSProperties,
  type ReactNode,
  useEffect,
  useId,
  useLayoutEffect,
  useRef,
  useState,
} from "react";

import { Icon } from "./Icon";
import { useT } from "./i18n";
import { phoneNow } from "./useMobile";
import { useDialog } from "./useDialog";

export type Aim = string;

type Side = "right" | "below" | "above";
type Spot = {
  ring: CSSProperties;
  card: CSSProperties;
  side: Side | "dock";
  ax: number;
  ay: number;
};

const PAD = 6;
const GAP = 14;
const MARGIN = 12;
const WIDTH = 340;

/**
 * Whether the dim-and-ring would leave room to read the card: a block taller
 * than most of the screen is a section, not a place, and the plain card is
 * the better way to talk about it.
 */
export function aimable(el: HTMLElement): boolean {
  const room = window.innerHeight * (phoneNow() ? 0.45 : 0.6);
  return el.getBoundingClientRect().height <= room;
}

/** The element a selector points at, if it is on screen. */
export function aimAt(selector: string): HTMLElement | null {
  for (const el of document.querySelectorAll<HTMLElement>(selector)) {
    if (el.getClientRects().length && getComputedStyle(el).visibility !== "hidden") {
      return el;
    }
  }
  return null;
}

const clamp = (v: number, lo: number, hi: number) => Math.max(lo, Math.min(hi, v));

function measure(el: HTMLElement, card: HTMLElement): Spot {
  const r = el.getBoundingClientRect();
  const radius = (parseFloat(getComputedStyle(el).borderTopLeftRadius) || 0) + PAD;
  const ring: CSSProperties = {
    top: r.top - PAD,
    left: r.left - PAD,
    width: r.width + PAD * 2,
    height: r.height + PAD * 2,
    borderRadius: radius,
  };
  const vw = window.innerWidth;
  const vh = window.innerHeight;
  if (phoneNow()) {
    const low = r.top + r.height / 2 > vh / 2;
    return {
      ring,
      side: "dock",
      ax: 0,
      ay: 0,
      card: low
        ? { top: `max(${MARGIN}px, env(safe-area-inset-top))`, bottom: "auto" }
        : { top: "auto", bottom: `max(${MARGIN}px, env(safe-area-inset-bottom))` },
    };
  }
  const w = Math.min(WIDTH, vw - MARGIN * 2);
  const h = card.offsetHeight;
  const centred = r.left + r.width / 2 - w / 2;
  const tries: Record<Side, { top: number; left: number; fits: boolean }> = {
    right: {
      left: r.right + PAD + GAP,
      top: r.top + r.height / 2 - h / 2,
      fits: r.right + PAD + GAP + w <= vw - MARGIN,
    },
    below: {
      top: r.bottom + PAD + GAP,
      left: centred,
      fits: r.bottom + PAD + GAP + h <= vh - MARGIN,
    },
    above: {
      top: r.top - PAD - GAP - h,
      left: centred,
      fits: r.top - PAD - GAP - h >= MARGIN,
    },
  };
  const order: Side[] = ["right", "below", "above"];
  const side = order.find((s) => tries[s].fits) ?? "below";
  const at = tries[side];
  const left = clamp(at.left, MARGIN, vw - w - MARGIN);
  const top = clamp(at.top, MARGIN, vh - h - MARGIN);
  return {
    ring,
    side,
    card: { top, left, width: w },
    ax: clamp(r.left + r.width / 2 - left, 22, w - 22),
    ay: clamp(r.top + r.height / 2 - top, 22, h - 22),
  };
}

export function Spotlight({
  chip,
  heading,
  body,
  progress,
  aim,
  skip,
  actions,
  onClose,
  announce,
  closeOnScrim = true,
  label,
}: {
  /** The kind of card ("New"); absent where the card is a stop of a guide. */
  chip?: string | null;
  /** The name of the list the card belongs to, when the card's own heading is
   *  not it (a "What's new" card names the list, not the release). */
  label?: string;
  heading: string;
  body: ReactNode;
  progress: string;
  /** Selector of what the card is about; resolved on every measure. */
  aim: Aim;
  /** The way out of the whole list; absent on the last card. */
  skip: { label: string; onSkip: (() => void) | null } | null;
  actions: ReactNode;
  onClose: () => void;
  /** What a screen reader hears when the card changes under a held focus. */
  announce: string;
  /** A click outside the card closes it; a guide would rather not lose its place to a stray click. */
  closeOnScrim?: boolean;
}) {
  const t = useT();
  const id = useId();
  const card = useRef<HTMLDivElement>(null);
  const [spot, setSpot] = useState<Spot | null>(null);
  // The ring glides between cards, but must not fly in from the corner on
  // the first one.
  const [glide, setGlide] = useState(false);
  useDialog(card);

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.key !== "Escape") return;
      // A field the reader is typing in keeps its own Escape (the search box
      // closes its panel); the card is not put away with it.
      const from = event.target as HTMLElement | null;
      if (
        from?.isContentEditable ||
        /^(INPUT|TEXTAREA|SELECT)$/.test(from?.tagName ?? "")
      ) {
        return;
      }
      onClose();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  useLayoutEffect(() => {
    // The page may hold the target below the fold (a guide stop lands on a
    // long page): bring it in first, so the ring is not drawn off screen. The
    // menu stays put while the page scrolls, so there is nothing to bring in.
    const first = aimAt(aim);
    if (first && !first.closest(".ag-nav")) {
      const at = first.getBoundingClientRect();
      if (at.top < 80 || at.bottom > window.innerHeight - 80) {
        first.scrollIntoView({
          block: phoneNow() ? "start" : "center",
          behavior: "instant",
        });
        if (phoneNow()) window.scrollBy(0, -88);
      }
    }
    const place = () => {
      const el = aimAt(aim);
      const box = card.current;
      if (!el || !box) return;
      setSpot(measure(el, box));
    };
    place();
    const frame = requestAnimationFrame(() => setGlide(true));
    let queued = 0;
    const again = () => {
      cancelAnimationFrame(queued);
      queued = requestAnimationFrame(place);
    };
    window.addEventListener("resize", again);
    window.addEventListener("scroll", again, true);
    const watch =
      typeof ResizeObserver === "undefined" ? null : new ResizeObserver(again);
    if (card.current) watch?.observe(card.current);
    return () => {
      cancelAnimationFrame(frame);
      cancelAnimationFrame(queued);
      window.removeEventListener("resize", again);
      window.removeEventListener("scroll", again, true);
      watch?.disconnect();
    };
  }, [aim]);

  const side = spot?.side ?? "below";
  return (
    <div className="ag-spot" role="presentation">
      <div className="ag-spot-block" onClick={closeOnScrim ? onClose : undefined} />
      <div
        className="ag-spot-ring"
        data-glide={glide ? "" : undefined}
        style={spot?.ring}
        aria-hidden="true"
      />
      <div
        ref={card}
        tabIndex={-1}
        className="ag-spot-card"
        data-side={side}
        role="dialog"
        aria-modal="true"
        aria-label={label}
        aria-labelledby={label ? undefined : `${id}-h`}
        aria-describedby={`${id}-b`}
        style={
          {
            ...spot?.card,
            visibility: spot ? undefined : "hidden",
            "--ax": `${spot?.ax ?? 0}px`,
            "--ay": `${spot?.ay ?? 0}px`,
          } as CSSProperties
        }
      >
        <header className="ag-spot-head">
          {chip ? <span className="ag-spot-chip">{chip}</span> : <span />}
          <span className="ag-spot-end">
            {skip?.onSkip ? (
              <button type="button" className="ag-tour-quiet" onClick={skip.onSkip}>
                {skip.label}
              </button>
            ) : null}
            <button
              type="button"
              className="ag-x ag-spot-x"
              aria-label={t("common.close")}
              onClick={onClose}
            >
              <Icon name="close" size={16} />
            </button>
          </span>
        </header>
        <span className="ag-sr" aria-live="polite">
          {announce}
        </span>
        <div key={heading} className="ag-spot-text ag-redraw">
          <h2 className="ag-spot-h" id={`${id}-h`}>
            {heading}
          </h2>
          <p className="ag-spot-body" id={`${id}-b`}>
            {body}
          </p>
        </div>
        <footer className="ag-spot-foot">
          <span className="ag-spot-step">{progress}</span>
          <span className="ag-spot-moves">{actions}</span>
        </footer>
        <i className="ag-spot-arrow" aria-hidden="true" />
      </div>
    </div>
  );
}
