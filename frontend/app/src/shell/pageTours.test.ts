import { describe, expect, it } from "vitest";

import {
  PAGE_TOURS,
  walkKey,
  walkKeys,
  walkOwed,
  walkPage,
  walkSelector,
} from "./pageTours";

// The copy, the anchors in the pages and the list the server keeps are held
// to the registry by `tests/test_page_walks.py`, which can read the files.
describe("page walks", () => {
  it("are two to four steps, one per thing the reader can do", () => {
    for (const [page, walk] of Object.entries(PAGE_TOURS)) {
      expect(walk.steps.length, page).toBeGreaterThanOrEqual(2);
      expect(walk.steps.length, page).toBeLessThanOrEqual(4);
    }
  });

  it("are owed until the account has had them", () => {
    expect(walkOwed("plan", undefined)).toBe(true);
    expect(walkOwed("plan", [])).toBe(true);
    expect(walkOwed("plan", ["plan"])).toBe(false);
    expect(walkOwed("portfolio", [])).toBe(false);
  });

  it("point at an anchor by its attribute", () => {
    expect(walkSelector("plan-tabs")).toBe('[data-walk~="plan-tabs"]');
  });

  it("give a tab with its own walk that walk, and the page's tabs the page's", () => {
    expect(walkKey("review", "journal")).toBe("review:journal");
    expect(walkKey("review", null)).toBe("review");
    expect(walkKey("review", "read")).toBe("review");
    expect(walkKey("plan", "goals")).toBe("plan");
    expect(walkKey("portfolio", null)).toBeNull();
  });

  it("leave a tab of a page with tab walks to its own walk or none", () => {
    expect(walkKey("review", "elsewhere")).toBeNull();
  });

  it("name a tab walk's copy and page", () => {
    expect(walkKeys("review:journal", "record").heading).toBe(
      "tour.walk_review_journal_record_h",
    );
    expect(walkPage("review:journal")).toBe("review");
  });
});
