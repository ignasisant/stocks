/**
 * The two ways a page says it is waiting: the working line under a press, and
 * the skeleton where a block will land.
 *
 * Both have to be heard as well as seen. A skeleton that was only a grey shape
 * left a screen reader with nothing where the block was coming, and a button
 * that only went disabled said nothing to anybody.
 *
 * Rendered to static markup: the question is what is drawn.
 */

import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { Skeleton } from "../shell/Layout";
import { Status } from "./Status";

beforeEach(() => {
  vi.stubGlobal("window", {
    location: { pathname: "/", search: "" },
    matchMedia: () => ({ matches: false }),
    addEventListener: () => {},
    removeEventListener: () => {},
  });
});
afterEach(() => vi.unstubAllGlobals());

describe("the working line", () => {
  it("is a status that reads its label, with the glyph kept out of it", () => {
    const out = renderToStaticMarkup(<Status label="Deleting every transaction" />);
    expect(out).toContain('role="status"');
    expect(out).toContain("Deleting every transaction");
    expect(out).toMatch(/<span[^>]*aria-hidden="true"[^>]*>✻<\/span>/);
  });
});

describe("the skeleton", () => {
  it("is a status that says it is loading, not a hidden shape", () => {
    const out = renderToStaticMarkup(<Skeleton rows={2} />);
    expect(out).toContain('role="status"');
    expect(out).toContain("common.loading");
    expect(out).not.toMatch(/class="ag-skeleton"[^>]*aria-hidden/);
    expect(out.match(/ag-skeleton-row/g)).toHaveLength(2);
  });

  it("draws the shape of a list, one mark and two lines a row", () => {
    const out = renderToStaticMarkup(<Skeleton shape="list" rows={3} />);
    expect(out.match(/data-w="mark"/g)).toHaveLength(3);
    expect(out.match(/data-w="(name|line)"/g)).toHaveLength(6);
  });

  it("draws the shape of a conversation, a question over its answer", () => {
    const out = renderToStaticMarkup(<Skeleton shape="thread" rows={2} />);
    expect(out.match(/data-w="asked"/g)).toHaveLength(2);
  });

  it("says the wait in the block's own words when it is given them", () => {
    const out = renderToStaticMarkup(<Skeleton label="Reading the memory" />);
    expect(out).toContain("Reading the memory");
    expect(out).not.toContain("common.loading");
  });
});
