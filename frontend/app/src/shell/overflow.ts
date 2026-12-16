/**
 * Where the page overflows the phone, and what shifts under the reader's thumb.
 *
 * Only measured, never fixed: this says which pages and which elements, so the
 * fixes can be aimed. Two things go to `POST /client-health` as `layout`
 * entries (`shell/health`), which the server files as `client.layout`:
 *
 * - an **overflow**: the page scrolls sideways, or an element sits outside the
 *   window with nothing around it to clip or scroll it. Checked once the page
 *   has loaded, a second later, and a second after each change of route. An
 *   element that already truncates with an ellipsis is left out;
 * - a **layout shift**: the biggest shift of a visit to a page, with the
 *   element that moved and the visit's total (CLS), sent when the reader leaves
 *   the page. Shifts right after a tap or a key (`hadRecentInput`) are the
 *   reader's own doing and do not count.
 *
 * What is long and what moved is told by selector (`div.card > span.name`),
 * the length of its text and whether that is long — never the text, which is
 * a reader's name, email or address. Each (page, element) is sent once and a
 * tab sends a handful, so a page stuck in a loop adds nothing.
 */
import { enqueue, flush, where } from "./health";

const SETTLE_MS = 1000;
/** Overflow by no more than this is a subpixel, not a cut-off word. */
const SLACK_PX = 2;
/** A visit under this CLS shifted too little to be worth a row. */
const MIN_CLS = 0.01;
/** Text this long is the kind that does not fit a phone. */
const LONG_TEXT = 30;
const MAX_OVERFLOWS = 12;
const MAX_SHIFTS = 8;
const PER_CHECK = 3;
const MAX_SCAN = 4000;
const MAX_DEPTH = 3;

const seen = new Set<string>();
let overflows = 0;
let shifts = 0;

/** `tag.class` with the classes that name a component, not a state or an id. */
function part(el: Element): string {
  const classes = String(el.getAttribute?.("class") ?? "")
    .split(/\s+/)
    .filter((c) => c && c.length <= 30 && !/\d/.test(c))
    .slice(0, 2);
  return el.tagName.toLowerCase() + classes.map((c) => `.${c}`).join("");
}

/** A short, stable way to say which element: up to three levels, no ids. */
export function selectorOf(el: Element): string {
  const parts: string[] = [];
  for (let n: Element | null = el; n && parts.length < MAX_DEPTH; n = n.parentElement) {
    if (n.tagName === "BODY" || n.tagName === "HTML") break;
    parts.unshift(part(n));
  }
  return (parts.join(" > ") || "html").slice(0, 120);
}

const textLength = (el: Element) => (el.textContent ?? "").trim().length;

function style(el: Element): CSSStyleDeclaration {
  return window.getComputedStyle(el);
}

/** Whether something between `el` and the page clips it or scrolls it. */
function contained(el: Element): boolean {
  for (let n = el.parentElement; n && n !== document.body; n = n.parentElement) {
    const x = style(n).overflowX;
    if (x !== "visible") return true;
  }
  return false;
}

function truncates(el: Element): boolean {
  const s = style(el);
  return s.textOverflow === "ellipsis" && s.overflowX !== "visible";
}

interface Overflow {
  el: Element;
  px: number;
}

/** The elements that stick out of the window, the innermost of each cluster. */
export function culprits(width: number): Overflow[] {
  const found: Overflow[] = [];
  const all = document.body?.querySelectorAll("*") ?? [];
  const limit = Math.min(all.length, MAX_SCAN);
  for (let i = 0; i < limit; i += 1) {
    const el = all[i]!;
    const r = el.getBoundingClientRect();
    if (r.width === 0 || r.height === 0) continue;
    const px = Math.max(r.right - width, -r.left);
    if (px <= SLACK_PX) continue;
    if (style(el).position === "fixed" || truncates(el) || contained(el)) continue;
    found.push({ el, px: Math.round(px) });
  }
  const outer = new Set(found.map((f) => f.el));
  return found
    .filter((f) => ![...outer].some((o) => o !== f.el && f.el.contains(o)))
    .sort((a, b) => b.px - a.px)
    .slice(0, PER_CHECK);
}

function viewport(): { vw: number; vh: number } {
  return { vw: window.innerWidth, vh: window.innerHeight };
}

function once(key: string): boolean {
  if (seen.has(key)) return false;
  seen.add(key);
  return true;
}

/** One overflow check of the page as it is now. */
export function checkOverflow(route = where()): void {
  const root = document.documentElement;
  const page = Math.max(0, root.scrollWidth - root.clientWidth);
  const found = culprits(root.clientWidth || window.innerWidth);
  if (page <= SLACK_PX && found.length === 0) return;
  if (found.length === 0) {
    if (overflows < MAX_OVERFLOWS && once(`${route}|html`)) {
      overflows += 1;
      enqueue({
        kind: "layout",
        what: "overflow",
        where: route,
        ...viewport(),
        html_px: page,
      });
    }
    return;
  }
  for (const { el, px } of found) {
    const selector = selectorOf(el);
    if (overflows >= MAX_OVERFLOWS || !once(`${route}|${selector}`)) continue;
    overflows += 1;
    const length = textLength(el);
    enqueue({
      kind: "layout",
      what: "overflow",
      where: route,
      ...viewport(),
      selector,
      px,
      html_px: page,
      text_len: length,
      long_text: length >= LONG_TEXT,
    });
  }
}

interface Shift extends PerformanceEntry {
  value: number;
  hadRecentInput: boolean;
  sources?: { node?: Node | null }[];
}

export interface Visit {
  route: string;
  cls: number;
  count: number;
  top: { value: number; selector: string; length: number } | null;
}

export const visit = (route: string): Visit => ({ route, cls: 0, count: 0, top: null });

export function report(v: Visit): void {
  if (v.cls < MIN_CLS || !v.top || shifts >= MAX_SHIFTS) return;
  if (!once(`${v.route}|shift|${v.top.selector}`)) return;
  shifts += 1;
  enqueue({
    kind: "layout",
    what: "shift",
    where: v.route,
    ...viewport(),
    cls: Math.round(v.cls * 1000) / 1000,
    shifts: v.count,
    largest: Math.round(v.top.value * 1000) / 1000,
    selector: v.top.selector,
    text_len: v.top.length,
    long_text: v.top.length >= LONG_TEXT,
  });
}

/** Take a shift into the visit: its value, and the element that moved most. */
export function addShift(v: Visit, entry: Shift): void {
  if (entry.hadRecentInput) return;
  v.cls += entry.value;
  v.count += 1;
  if (v.top && entry.value <= v.top.value) return;
  const node = entry.sources?.find((s) => s.node?.nodeType === 1)?.node as
    Element | undefined;
  v.top = {
    value: entry.value,
    selector: node ? selectorOf(node) : "?",
    length: node ? textLength(node) : 0,
  };
}

/** Start measuring. Called once, at boot. */
export function watchOverflow(): void {
  if (typeof window === "undefined" || typeof document === "undefined") return;
  try {
    const timers: ReturnType<typeof setTimeout>[] = [];
    const later = (route: string) => {
      timers.forEach(clearTimeout);
      timers.length = 0;
      timers.push(setTimeout(() => safely(() => checkOverflow(route)), SETTLE_MS));
    };
    later(where());
    window.addEventListener("load", () => later(where()));

    let current = visit(where());
    const Observer = (window as { PerformanceObserver?: typeof PerformanceObserver })
      .PerformanceObserver;
    if (Observer?.supportedEntryTypes?.includes("layout-shift")) {
      new Observer((list) => {
        for (const e of list.getEntries() as Shift[]) addShift(current, e);
      }).observe({ type: "layout-shift", buffered: true });
    }

    let path = window.location.pathname;
    window.addEventListener("popstate", () => {
      const next = window.location.pathname;
      if (next === path) return;
      path = next;
      report(current);
      current = visit(where());
      later(current.route);
    });
    const leave = () => {
      report(current);
      current = visit(current.route);
      flush();
    };
    document.addEventListener("visibilitychange", () => {
      if (document.visibilityState === "hidden") leave();
    });
    window.addEventListener("pagehide", leave);
  } catch {
    /* measuring must never stop the app from starting */
  }
}

function safely(run: () => void): void {
  try {
    run();
  } catch {
    /* a page that cannot be measured is one number fewer */
  }
}

/** Tests only. */
export function _reset(): void {
  seen.clear();
  overflows = 0;
  shifts = 0;
}
