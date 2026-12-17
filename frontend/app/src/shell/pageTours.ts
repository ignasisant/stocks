/**
 * The pages that walk a reader through themselves: a spotlight over one part
 * of the page at a time, the rest dimmed (`PageTour`).
 *
 * A page is walked once per account, the first time it is opened; the server
 * keeps who has had it (`page_tours_seen`, `onboarding.PAGE_TOURS`) and the
 * page's header lets the reader open it again. A tab with a screen of its own
 * (Sell or add → History) has its own walk, keyed `page:tab`, owed the first
 * time that tab is opened; the page's walk is for its other tabs. What a step points at is an
 * element carrying `data-walk="<anchor>"`, so the page owns its anchors and
 * nothing here knows its markup.
 *
 * Keep a walk to two to four steps, one per thing the reader can *do* on the
 * page, never one per thing it shows. A page that needs more is a page that
 * wants a redesign, or a lesson.
 */

export type WalkStep = {
  /** Half of the copy key: `tour.walk_<page>_<id>_h` and `_b`. */
  id: string;
  /** The page's `?tab=` this step is on; the walk moves there before it points. */
  tab?: string;
  /** The `data-walk` anchor the step rings. */
  anchor: string;
};

export type Walk = {
  /** The tab a page opens on with no `?tab=`; where the walk puts the reader back. */
  home?: string;
  steps: WalkStep[];
};

export const PAGE_TOURS: Record<string, Walk> = {
  "review:journal": {
    steps: [
      { id: "record", tab: "journal", anchor: "jr-record" },
      { id: "filters", tab: "journal", anchor: "jr-filters" },
      { id: "entry", tab: "journal", anchor: "jr-entry" },
    ],
  },
  review: {
    home: "read",
    steps: [
      { id: "plan", tab: "read", anchor: "rev-plan" },
      { id: "verdict", tab: "read", anchor: "rev-verdict" },
      { id: "weigh", tab: "read", anchor: "rev-weigh" },
      { id: "ask", tab: "read", anchor: "rev-ask" },
    ],
  },
  today: {
    steps: [
      { id: "tools", anchor: "td-tools" },
      { id: "kpis", anchor: "td-kpis" },
      { id: "tabs", anchor: "td-tabs" },
    ],
  },
  import: {
    steps: [
      { id: "drop", anchor: "im-drop" },
      { id: "ways", anchor: "im-ways" },
      { id: "steps", anchor: "im-steps" },
    ],
  },
  plan: {
    home: "profile",
    steps: [
      { id: "tabs", tab: "profile", anchor: "plan-tabs" },
      { id: "ask", tab: "goals", anchor: "plan-ask" },
      { id: "rules", tab: "rules", anchor: "rules-sum" },
    ],
  },
};

export const walkSelector = (anchor: string) => `[data-walk~="${anchor}"]`;

/** The copy keys of a step; `key` is a walk's key (`plan`, `review:journal`). */
export const walkKeys = (key: string, id: string) => {
  const stem = `tour.walk_${key.replace(":", "_")}_${id}`;
  return { heading: `${stem}_h`, body: `${stem}_b` };
};

/** The page a walk's key belongs to. */
export const walkPage = (key: string) => key.split(":")[0]!;

/**
 * Which walk the screen on show owes: the tab's own when it has one, else
 * the page's — unless the tab is another tab's own, which the page's walk
 * does not describe.
 */
export function walkKey(page: string, tab: string | null): string | null {
  if (tab && `${page}:${tab}` in PAGE_TOURS) return `${page}:${tab}`;
  if (!(page in PAGE_TOURS)) return null;
  const own = Object.keys(PAGE_TOURS).some((key) => key.startsWith(`${page}:`));
  return own && tab && tab !== PAGE_TOURS[page]!.home ? null : page;
}

/** Whether a walk is one this account has not had. */
export function walkOwed(key: string, seen: readonly string[] | undefined): boolean {
  return key in PAGE_TOURS && !(seen ?? []).includes(key);
}

// A press on the header's "How it works" reaches the walk, which lives in the
// shell and not in the page.
const listeners = new Set<(page: string) => void>();

export function openWalk(page: string): void {
  for (const listener of listeners) listener(page);
}

export function onWalk(listener: (page: string) => void): () => void {
  listeners.add(listener);
  return () => listeners.delete(listener);
}
