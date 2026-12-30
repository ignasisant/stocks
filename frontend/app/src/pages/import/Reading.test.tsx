/** The wait for a preview: every step is on screen from the start, one is under
 *  way, and what the file holds is said once it is known. */

import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { ReadingSteps } from "./Reading";
import { BEFORE, STEPS } from "./readSteps";

const drawn = (at: Partial<typeof BEFORE>, seconds = 2) =>
  renderToStaticMarkup(<ReadingSteps at={{ ...BEFORE, ...at }} seconds={seconds} />);
const count = (html: string, name: string) =>
  html.split(`class="ims-reading-${name}"`).length - 1;

describe("ReadingSteps", () => {
  it("draws every step at once, so nothing moves as they are ticked", () => {
    for (const step of STEPS) {
      const html = drawn({ step });
      expect(html.split("<li").length - 1).toBe(STEPS.length);
      expect(count(html, "on")).toBe(1);
      expect(count(html, "done")).toBe(STEPS.indexOf(step));
    }
  });

  it("says what was found on the step that found it, whatever comes after", () => {
    expect(drawn({ step: "check", rows: 140, source: "Revolut" })).toContain("Revolut");
    expect(drawn({ step: "check" })).not.toContain("Revolut");
  });

  it("owns up to a long wait", () => {
    expect(drawn({}, 40)).toContain("import.read_long");
    expect(drawn({}, 5)).not.toContain("import.read_long");
  });
});
