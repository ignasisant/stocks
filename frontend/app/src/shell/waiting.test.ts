import { describe, expect, it } from "vitest";
import { offer, PRESSED_MS } from "./waiting";

const AT = 1_798_000_000;
const waiting = { id: "c_1", title: "Resumen diario", summary: true, at: AT };
const soon = AT * 1000 + 6 * 60_000;

describe("what to do about a notification nobody opened", () => {
  it("opens it on an iPhone app launched minutes after", () => {
    expect(offer(waiting, soon, { iosApp: true, open: false })).toBe("open");
  });

  it("only says so later on, elsewhere, or over an open drawer", () => {
    const late = AT * 1000 + PRESSED_MS + 1;
    expect(offer(waiting, late, { iosApp: true, open: false })).toBe("say");
    expect(offer(waiting, soon, { iosApp: false, open: false })).toBe("say");
    expect(offer(waiting, soon, { iosApp: true, open: true })).toBe("say");
  });
});
