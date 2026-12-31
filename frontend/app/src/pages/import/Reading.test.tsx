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

  it("names the file in the chat, and keeps each step to one line", () => {
    const chat = (at: Partial<typeof BEFORE>, seconds = 2) =>
      renderToStaticMarkup(
        <ReadingSteps at={{ ...BEFORE, ...at }} filename="a.csv" seconds={seconds} />,
      );
    const check = chat({ step: "check" });
    expect(check).toContain("chat.work_reading");
    expect(check).toContain('ims-reading-foot">import.read_check_note');
    expect(check).toContain('ims-reading-said"></span>');
    expect(chat({ step: "check" }, 40)).toContain('foot">import.read_long');
    expect(chat({ step: "totals" })).toContain('foot">import.read_nothing_saved');
    expect(drawn({})).not.toContain("chat.work_reading");
  });

  it("owns up to a long wait", () => {
    expect(drawn({}, 40)).toContain("import.read_long");
    expect(drawn({}, 5)).not.toContain("import.read_long");
  });
});
