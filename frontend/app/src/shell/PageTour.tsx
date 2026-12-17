/**
 * A page's first-visit walk: the page dims and one part of it at a time is
 * ringed with a line on how to use it (`Spotlight`). Where `PageTip` is a card
 * of lines for a newcomer, this points at the thing itself, and every account
 * is owed it once per page (`pageTours.ts`).
 *
 * It is one interruption among the shell's others, so it opens only when none
 * of them has: not while the tour, the welcome or "what's new" is up or parked,
 * not on a load that one already took, and it takes the load's nudge slot so
 * the rating prompt does not follow it. Left unopened it stays owed.
 *
 * A step on another tab moves the page there and is looked for until it
 * draws (the tab fetches before it shows); one that never shows, or is too
 * big to point at, is skipped. Whichever way the walk ends the page is marked
 * walked and put back on the tab the reader was on. By hand, from the page's
 * header, it opens whenever asked.
 */

import { useEffect, useRef, useState } from "react";

import { send } from "./api";
import { Icon } from "./Icon";
import { useT } from "./i18n";
import { onIdle } from "./idle";
import {
  onWalk,
  openWalk,
  PAGE_TOURS,
  walkKey,
  walkKeys,
  walkOwed,
  walkPage,
  walkSelector,
} from "./pageTours";
import { useRoute } from "./router";
import { useSession } from "./session";
import { aimable, aimAt, Spotlight } from "./Spotlight";
import { claimNudge, isTouring, readPark, whenFirstLoadDecided } from "./tourPark";

/** How long a step's anchor is waited for: a tab's data may still be on its way. */
const WAIT_MS = 30000;
const POLL_MS = 150;

export function PageTour() {
  const t = useT();
  const { prefs, reload } = useSession();
  const { page, params, setParams } = useRoute();
  // The walk the screen owes: the tab's own, or the page's.
  const key = walkKey(page, params.get("tab"));
  // The key of the walk on screen, fixed when it opened: its steps move
  // between tabs, and the walk must not change under the reader when they do.
  const [open, setOpen] = useState<string | null>(null);
  const walk = open ? PAGE_TOURS[open] : undefined;
  const [at, setAt] = useState(0);
  // Read in this document before the write lands, as `PageTip` does.
  const [walked, setWalked] = useState<string[]>([]);
  const [ready, setReady] = useState(false);
  // Steps with nothing to point at on this screen (a phone gives a target
  // less room), by id: left out of "Step n of m" so the count has no gaps.
  const [skipped, setSkipped] = useState<string[]>([]);
  // Which way the reader is going, so a skipped step is passed over rather
  // than bounced off when they press Back.
  const heading = useRef<1 | -1>(1);
  const started = useRef<{ tab: string | null; shown: boolean }>({
    tab: null,
    shown: false,
  });
  const owed =
    key !== null && walkOwed(key, [...(prefs.page_tours_seen ?? []), ...walked]);

  const begin = () => {
    if (key === null) return;
    started.current = { tab: params.get("tab"), shown: false };
    setAt(0);
    setReady(false);
    setSkipped([]);
    heading.current = 1;
    setOpen(key);
  };

  // The first visit: once the load's own interruptions are settled.
  useEffect(() => {
    if (!owed || open) return;
    let alive = true;
    const cancel = onIdle(() => {
      void whenFirstLoadDecided().then((interrupted) => {
        if (!alive || interrupted || isTouring() || readPark()) return;
        if (!claimNudge()) return;
        begin();
      });
    });
    return () => {
      alive = false;
      cancel();
    };
    // `begin` reads the route at the moment of opening, on purpose.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [owed, open, key]);

  // The header's button.
  useEffect(
    () =>
      onWalk((asked) => {
        if (asked === page && !open) begin();
      }),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [page, key, open],
  );

  // Leaving the page ends its walk; it is not marked, it was not finished.
  useEffect(() => {
    if (open && walkPage(open) !== page) setOpen(null);
  }, [open, page]);

  const step = walk ? walk.steps[at] : undefined;
  const home = walk?.home ?? null;

  // Bring the step's tab up, then wait for its anchor.
  useEffect(() => {
    if (!step) return;
    setReady(false);
    if (step.tab && (params.get("tab") ?? home) !== step.tab) {
      setParams({ tab: step.tab });
    }
    const selector = walkSelector(step.anchor);
    let tries = 0;
    let alive = true;
    const look = () => {
      const el = aimAt(selector);
      if (el && aimable(el)) {
        started.current.shown = true;
        setReady(true);
        return true;
      }
      // Too big to point at (a phone gives a target less room): no use
      // waiting for it to get smaller. Never showed: after the wait.
      if (!el && ++tries * POLL_MS < WAIT_MS) return false;
      if (alive) {
        setSkipped((ids) => (ids.includes(step!.id) ? ids : [...ids, step!.id]));
        go(heading.current);
      }
      return true;
    };
    if (look()) return;
    const timer = window.setInterval(
      () => look() && window.clearInterval(timer),
      POLL_MS,
    );
    return () => {
      alive = false;
      window.clearInterval(timer);
    };
    // The tab moves with the step, so `params` is read when it changes, not watched.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [step?.id, open]);

  if (!open || !walk || !step) return null;
  const last = at === walk.steps.length - 1;
  const keys = walkKeys(open!, step.id);

  function go(by: 1 | -1) {
    heading.current = by;
    const to = at + by;
    if (!walk || to >= walk.steps.length || to < 0) return end();
    setAt(to);
  }

  function end() {
    const shown = started.current.shown;
    setOpen(null);
    setReady(false);
    // Back on the tab the reader was on.
    if (walk?.home !== undefined) {
      setParams({ tab: started.current.tab ?? undefined });
    }
    // A walk that never drew a step was not seen: it stays owed.
    if (!shown) return;
    const done = open!;
    setWalked((keys) => [...keys, done]);
    void send("POST", `/onboarding/page-tours/${done}`, {}, { touches: ["/prefs"] })
      .then(reload)
      // Closed for this visit either way; a failed write is one more walk
      // on the next load, not an error worth showing.
      .catch(() => undefined);
  }

  if (!ready) return null;
  const passed = walk.steps.slice(0, at).filter((s) => skipped.includes(s.id)).length;
  const progress = t("tour.progress", {
    n: at + 1 - passed,
    total: walk.steps.length - skipped.length,
  });
  return (
    <Spotlight
      heading={t(keys.heading)}
      body={t(keys.body)}
      progress={progress}
      announce={`${progress}: ${t(keys.heading)}`}
      aim={walkSelector(step.anchor)}
      closeOnScrim={false}
      onClose={end}
      skip={last ? null : { label: t("tour.skip"), onSkip: end }}
      actions={
        <>
          {at > 0 ? (
            <button type="button" className="ag-tour-quiet" onClick={() => go(-1)}>
              {t("tour.back")}
            </button>
          ) : null}
          <button type="button" className="ag-tour-cta" onClick={() => go(1)}>
            {last ? t("tour.finish") : t("tour.next")}
          </button>
        </>
      }
    />
  );
}

/** The page header's way back into its walk. */
export function WalkButton({ page }: { page: string }) {
  const t = useT();
  if (!(page in PAGE_TOURS)) return null;
  return (
    <button type="button" className="pr-walk" onClick={() => openWalk(page)}>
      <Icon name="lightbulb" size={16} />
      <span>{t("tour.walk_button")}</span>
    </button>
  );
}
