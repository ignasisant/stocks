/**
 * The reader's place on a page that changes height under them
 * (`shell/keepPlace`): which block is kept, and that the page is scrolled by
 * exactly how far it moved — and never against the reader.
 *
 * Node only, like the other shell tests: nothing is laid out here, so the
 * page is a list of boxes the test moves by hand. What a browser actually
 * does with it is measured outside the suite.
 */

import { beforeEach, describe, expect, it } from "vitest";
import { keepers, placeKeeper, type Box } from "./keepPlace";

const SCREEN = 800;

describe("keepers", () => {
  it("keeps the drawn block that takes most of the screen", () => {
    const boxes = [
      { top: -300, bottom: 100, loaded: true },
      { top: 100, bottom: 700, loaded: true },
      { top: 700, bottom: 1300, loaded: true },
    ];
    expect(keepers(boxes, SCREEN)).toEqual([1, 0, 2]);
  });

  it("keeps a drawn block before the placeholder above it, however large", () => {
    const boxes = [
      { top: -100, bottom: 500, loaded: false },
      { top: 516, bottom: 780, loaded: true },
    ];
    expect(keepers(boxes, SCREEN)[0]).toBe(1);
  });

  it("does not keep the edge of a drawn block over the placeholder being watched", () => {
    // Ten px of a card at the foot of the screen, under a placeholder that
    // fills it: keeping the edge would send the placeholder's heading up
    // and away as it fills in.
    const boxes = [
      { top: 40, bottom: 790, loaded: false },
      { top: 790, bottom: 1400, loaded: true },
    ];
    expect(keepers(boxes, SCREEN)[0]).toBe(0);
  });

  it("keeps the upper of two drawn blocks around a placeholder", () => {
    // A card cut by the top of the screen, a placeholder, a small card under
    // it. Kept on the small one, the placeholder would fill in upwards and
    // carry the first card off the screen with it.
    const boxes = [
      { top: -166, bottom: 187, loaded: true },
      { top: 203, bottom: 556, loaded: false },
      { top: 572, bottom: 696, loaded: true },
    ];
    expect(keepers(boxes, 844)).toEqual([0, 2, 1]);
  });

  it("keeps the lower block when it clearly takes more of the screen", () => {
    const boxes = [
      { top: -500, bottom: 100, loaded: true },
      { top: 100, bottom: 800, loaded: true },
    ];
    expect(keepers(boxes, SCREEN)).toEqual([1, 0]);
  });

  it("leaves out what is off screen", () => {
    const boxes = [
      { top: -900, bottom: -10, loaded: true },
      { top: 10, bottom: 300, loaded: true },
      { top: 900, bottom: 1200, loaded: true },
    ];
    expect(keepers(boxes, SCREEN)).toEqual([1]);
  });

  it("is empty with nothing on screen", () => {
    expect(keepers([], SCREEN)).toEqual([]);
  });
});

describe("placeKeeper", () => {
  /** Each block's top and bottom on the page, not on screen. */
  let page: Record<string, [number, number]> = {};
  let y = 0;
  let held = false;
  let steps: number[] = [];

  const onScreen = (id: string): Box => {
    const [top, bottom] = page[id]!;
    return { top: top - y, bottom: bottom - y, loaded: true };
  };

  function keeper() {
    return placeKeeper<string>({
      y: () => y,
      height: () => SCREEN,
      blocks: () => Object.keys(page).map((el) => ({ el, box: onScreen(el) })),
      top: (el) => (el in page ? onScreen(el).top : null),
      scrollBy: (top) => {
        steps.push(top);
        y += top;
      },
      held: () => held,
    });
  }

  /** Everything from `id` down moves by `by`: what is above it grew. */
  function push(id: string, by: number) {
    let under = false;
    for (const [key, box] of Object.entries(page)) {
      if (key === id) under = true;
      if (under) {
        box[0] += by;
        box[1] += by;
      }
    }
  }

  /** The reader scrolls to `to` and stops there. */
  function scrollTo(place: ReturnType<typeof keeper>, to: number) {
    y = to;
    expect(place.scrolled()).toBe(true);
    place.stopped();
  }

  beforeEach(() => {
    page = { a: [0, 600], b: [600, 1200], c: [1200, 1800], d: [1800, 2400] };
    y = 0;
    held = false;
    steps = [];
  });

  it("scrolls by how far the block being read moved", () => {
    const place = keeper();
    scrollTo(place, 1300);
    // The reader is on "c", 100 px of it already gone by. "b" grows by 240.
    push("c", 240);
    place.keep();
    expect(steps).toEqual([240]);
    expect(onScreen("c").top).toBe(-100);
  });

  it("follows a block that came up, too", () => {
    const place = keeper();
    scrollTo(place, 1300);
    push("c", -400);
    place.keep();
    expect(steps).toEqual([-400]);
  });

  it("leaves the page alone when nothing moved", () => {
    const place = keeper();
    scrollTo(place, 1300);
    place.keep();
    expect(steps).toEqual([]);
  });

  it("does not take its own step for the reader's", () => {
    const place = keeper();
    scrollTo(place, 1300);
    push("c", 240);
    place.keep();
    expect(place.scrolled()).toBe(false);
    // So the next card to land is made up for as well.
    push("c", 90);
    place.keep();
    expect(steps).toEqual([240, 90]);
  });

  it("puts back what the browser's own anchoring left short", () => {
    const place = keeper();
    scrollTo(place, 1300);
    // 256 px more above "c", and the browser scrolled 182 of them by itself.
    push("c", 256);
    y += 182;
    expect(place.scrolled()).toBe(false);
    expect(steps).toEqual([74]);
  });

  it("leaves the browser's anchoring alone when it kept the block in place", () => {
    const place = keeper();
    scrollTo(place, 1300);
    push("c", 256);
    y += 256;
    expect(place.scrolled()).toBe(false);
    expect(steps).toEqual([]);
  });

  it("takes a notch of the wheel for the reader's, whatever landed with it", () => {
    const place = keeper();
    scrollTo(place, 1300);
    // 50 px more above "c" in the frame the reader scrolled 100.
    push("c", 50);
    y += 100;
    expect(place.scrolled()).toBe(true);
    expect(steps).toEqual([]);
  });

  it("leaves a page the app opened at its top where it is", () => {
    const place = keeper();
    scrollTo(place, 1300);
    // Another company on the same screen: its sections stand elsewhere.
    push("a", 400);
    y = 0;
    expect(place.scrolled()).toBe(true);
    expect(steps).toEqual([]);
  });

  it("leaves a scroll the other way from the change alone", () => {
    const place = keeper();
    scrollTo(place, 1300);
    push("c", 256);
    y -= 300;
    expect(place.scrolled()).toBe(true);
    expect(steps).toEqual([]);
  });

  it("does not take a change mid-scroll for the browser's anchoring", () => {
    const place = keeper();
    scrollTo(place, 1300);
    y += 40;
    expect(place.scrolled()).toBe(true);
    push("c", 256);
    y += 40;
    expect(place.scrolled()).toBe(true);
    expect(steps).toEqual([]);
  });

  it("keeps nothing at the top of the page", () => {
    const place = keeper();
    place.note();
    push("b", 300);
    place.keep();
    expect(steps).toEqual([]);
  });

  it("does not put the page back while the reader is scrolling", () => {
    const place = keeper();
    scrollTo(place, 1300);
    y = 1500;
    place.scrolled();
    push("c", 240);
    place.keep();
    expect(steps).toEqual([]);
    // Where they stop is the new place: nothing to make up for.
    place.stopped();
    place.keep();
    expect(steps).toEqual([]);
  });

  it("does not put the page back under a finger", () => {
    const place = keeper();
    scrollTo(place, 1300);
    place.touch(true);
    push("c", 240);
    place.keep();
    expect(steps).toEqual([]);
    place.touch(false);
    place.keep();
    expect(steps).toEqual([240]);
  });

  it("waits for a hold on the page's scroll, then keeps the place it left", () => {
    const place = keeper();
    scrollTo(place, 1300);
    held = true;
    push("c", 240);
    place.keep();
    expect(steps).toEqual([]);
    held = false;
    place.freed();
    push("c", 60);
    place.keep();
    expect(steps).toEqual([60]);
  });

  it("keeps what a hold left in place, not the larger block under it", () => {
    const place = keeper();
    scrollTo(place, 1000);
    held = true;
    held = false;
    place.freed("b");
    // "b" loses 200 px: what is under it comes up, and "b" stays put.
    push("c", -200);
    place.keep();
    expect(steps).toEqual([]);
  });

  it("keeps the block the reader pressed, not the larger one under it", () => {
    const place = keeper();
    // 200 px of "b", then 600 of "c": "c" is the one kept — until "b" is pressed.
    scrollTo(place, 1000);
    place.pressed("b");
    // "b" folds: everything under it comes up, and "b" stays where it was.
    push("c", -200);
    place.keep();
    expect(steps).toEqual([]);
  });

  it("forgets the pressed block once the reader scrolls on", () => {
    const place = keeper();
    scrollTo(place, 1000);
    place.pressed("b");
    scrollTo(place, 1050);
    push("c", -200);
    place.keep();
    expect(steps).toEqual([-200]);
  });

  it("falls back to the next block when the one kept is gone", () => {
    const place = keeper();
    scrollTo(place, 1300);
    // "c" answered nothing and went; "d" comes up by its 600.
    delete page.c;
    push("d", -600);
    place.keep();
    expect(steps).toEqual([-600]);
  });

  it("notes the page afresh when everything it kept is gone", () => {
    const place = keeper();
    scrollTo(place, 1300);
    page = { x: [0, 2000], z: [2000, 4000] };
    place.keep();
    expect(steps).toEqual([]);
    push("x", 150);
    place.keep();
    expect(steps).toEqual([150]);
  });
});
