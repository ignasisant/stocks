/**
 * The overflow and layout-shift report: what sticks out of the phone and what shifts, by selector.
 */

import { afterEach, describe, expect, it, vi } from "vitest";

vi.mock("./api", () => ({ BASE: "/api/v1" }));

import { flush } from "./health";
import {
  _reset,
  addShift,
  checkOverflow,
  culprits,
  report,
  selectorOf,
  visit,
} from "./overflow";

interface Box {
  tag?: string;
  cls?: string;
  text?: string;
  left?: number;
  right?: number;
  overflowX?: string;
  textOverflow?: string;
  position?: string;
  parent?: unknown;
}

const els = new Map<object, Box>();

function el(box: Box): Element & { contains: (o: unknown) => boolean } {
  const e = {
    nodeType: 1,
    tagName: (box.tag ?? "div").toUpperCase(),
    textContent: box.text ?? "",
    parentElement: (box.parent as Element | undefined) ?? null,
    getAttribute: () => box.cls ?? "",
    getBoundingClientRect: () => ({
      left: box.left ?? 0,
      right: box.right ?? 100,
      width: (box.right ?? 100) - (box.left ?? 0),
      height: 20,
    }),
    contains: (o: unknown) => {
      for (
        let n = o as { parentElement?: unknown } | null;
        n;
        n = n.parentElement as never
      )
        if (n === e) return true;
      return false;
    },
  };
  els.set(e, box);
  return e as never;
}

function page(elements: Element[], scrollWidth = 375) {
  const posts: { events: Record<string, unknown>[] }[] = [];
  vi.stubGlobal("fetch", (_: string, init: { body: string }) => {
    posts.push(JSON.parse(init.body));
    return Promise.resolve({});
  });
  vi.stubGlobal("window", {
    location: { pathname: "/profile" },
    innerWidth: 375,
    innerHeight: 700,
    getComputedStyle: (e: object) => ({
      overflowX: els.get(e)?.overflowX ?? "visible",
      textOverflow: els.get(e)?.textOverflow ?? "clip",
      position: els.get(e)?.position ?? "static",
    }),
  });
  vi.stubGlobal("document", {
    querySelector: () => null,
    body: { querySelectorAll: () => elements },
    documentElement: { scrollWidth, clientWidth: 375 },
  });
  return posts;
}

afterEach(() => {
  vi.unstubAllGlobals();
  els.clear();
  _reset();
});

describe("selectorOf", () => {
  it("names the element by tag and component classes, three levels, no ids or digits", () => {
    const card = el({ cls: "card row-2 big", tag: "section" });
    const name = el({ cls: "name", tag: "span", parent: card });
    expect(selectorOf(name)).toBe("section.card.big > span.name");
  });
});

describe("overflow", () => {
  it("reports the innermost element sticking out, with its text length but not the text", () => {
    const wrap = el({ cls: "row", right: 500 });
    const email = el({
      cls: "email",
      tag: "span",
      right: 480,
      text: "a.very.long.address@example-company.com",
      parent: wrap,
    });
    const posts = page([wrap, email], 500);
    checkOverflow("profile");
    flush();
    const [event] = posts.flatMap((p) => p.events);
    expect(event).toMatchObject({
      kind: "layout",
      what: "overflow",
      where: "profile",
      vw: 375,
      vh: 700,
      selector: "div.row > span.email",
      px: 105,
      html_px: 125,
      long_text: true,
    });
    expect(JSON.stringify(event)).not.toContain("example-company");
  });

  it("leaves out what truncates, what a scroller clips and what is fixed", () => {
    const scroller = el({ overflowX: "auto" });
    const inside = el({ right: 900, parent: scroller });
    const ellipsis = el({ right: 900, overflowX: "hidden", textOverflow: "ellipsis" });
    const fixed = el({ right: 900, position: "fixed" });
    page([scroller, inside, ellipsis, fixed]);
    expect(culprits(375)).toEqual([]);
  });

  it("says the page scrolls sideways even when no element is to blame", () => {
    const posts = page([], 420);
    checkOverflow("home");
    flush();
    expect(posts[0]!.events[0]).toMatchObject({ what: "overflow", html_px: 45 });
    expect(posts[0]!.events[0]).not.toHaveProperty("selector");
  });

  it("is quiet on a page that fits", () => {
    const posts = page([el({ right: 300 })]);
    checkOverflow("home");
    flush();
    expect(posts).toHaveLength(0);
  });

  it("sends the same element once per route, and a handful in all", () => {
    const posts = page([el({ cls: "wide", right: 600 })], 600);
    checkOverflow("home");
    checkOverflow("home");
    checkOverflow("plan");
    flush();
    expect(posts.flatMap((p) => p.events)).toHaveLength(2);
  });
});

describe("layout shift", () => {
  const entry = (value: number, extra: Record<string, unknown> = {}) =>
    ({ value, hadRecentInput: false, ...extra }) as never;

  it("adds up a visit and names the element that moved most", () => {
    const posts = page([]);
    const card = el({ cls: "hero", text: "x".repeat(40) });
    const v = visit("ticker");
    addShift(v, entry(0.02, { sources: [{ node: el({ cls: "small" }) }] }));
    addShift(v, entry(0.08, { sources: [{ node: card }] }));
    addShift(v, entry(0.5, { hadRecentInput: true }));
    report(v);
    flush();
    const [event] = posts.flatMap((p) => p.events);
    expect(event).toMatchObject({
      what: "shift",
      where: "ticker",
      cls: 0.1,
      largest: 0.08,
      shifts: 2,
      long_text: true,
    });
  });

  it("skips a visit that barely moved", () => {
    const posts = page([]);
    const v = visit("home");
    addShift(v, entry(0.004, { sources: [] }));
    report(v);
    flush();
    expect(posts).toHaveLength(0);
  });
});
