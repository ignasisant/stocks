/**
 * The calendar link's three doors, and the folds the grid shares with the list.
 * Static markup, no catalog: copy comes out as its key.
 */

import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, describe, expect, it, vi } from "vitest";

import { Undated } from "./Agenda";
import AddToCalendar, { feedUrl, googleAdd, webcal } from "./AddToCalendar";
import { Folds } from "./ResultList";
import type { CalendarEvent, CalendarResult } from "./data";

describe("the calendar link", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("is the API's address on this origin, ending in .ics", () => {
    vi.stubGlobal("window", { location: { origin: "https://x.test" } });
    const url = feedUrl("/earnings/feed/abc/calendar.ics");
    expect(url).toMatch(/\/api\/v1\/earnings\/feed\/abc\/calendar\.ics$/);
  });

  it("opens in Apple Calendar as webcal and in Google by address", () => {
    expect(webcal("https://x.test/api/v1/a.ics")).toBe("webcal://x.test/api/v1/a.ics");
    expect(googleAdd("https://x.test/a.ics")).toBe(
      "https://calendar.google.com/calendar/r?cid=webcal%3A%2F%2Fx.test%2Fa.ics",
    );
  });

  it("starts as one closed button, with no link asked for", () => {
    const html = renderToStaticMarkup(<AddToCalendar />);
    expect(html).toContain("earnings.add_cal");
    expect(html).toContain('aria-expanded="false"');
    expect(html).not.toContain('id="earn-feed-panel"');
  });
});

describe("under the grid", () => {
  const undated: CalendarEvent = { ticker: "NVDA", date: null, days_until: null };
  const dated: CalendarEvent = { ticker: "AAPL", date: "2026-12-10", days_until: 9 };
  const past: CalendarResult = {
    ticker: "MSFT",
    date: "2026-10-01",
    eps_estimate: 2,
    reported_eps: 2.4,
    surprise_pct: 20,
    beat: true,
  };

  it("lists prints with no day yet, and only those", () => {
    const html = renderToStaticMarkup(<Undated events={[undated, dated]} />);
    expect(html).toContain("earnings.week_undated");
    expect(html).toContain("NVDA");
    expect(html).not.toContain("AAPL");
    expect(renderToStaticMarkup(<Undated events={[dated]} />)).toBe("");
  });

  it("carries the past prints fold", () => {
    const html = renderToStaticMarkup(
      <Folds results={[past]} dividends={[]} trades={[]} payments={[]} />,
    );
    expect(html).toContain("earnings.past_results");
  });
});
