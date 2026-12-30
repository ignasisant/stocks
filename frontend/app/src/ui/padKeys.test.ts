import { describe, expect, it } from "vitest";

import { amount, decimalMark, typed, typedPrice } from "../shell/numbers";
import { type PadKey, press } from "./padKeys";

/** Type `keys` one after another from an empty field, caret at the end. */
function run(keys: PadKey[], from = "", mark = ","): string {
  let text = from;
  let at = from.length;
  for (const key of keys) {
    const next = press(text, at, at, key, mark);
    if (next) ({ text, at } = next);
  }
  return text;
}

describe("press", () => {
  it("edits a figure that came with a minus", () => {
    expect(run(["delete", "5"], "-3")).toBe("-5");
    expect(run(["mark", "5"], "-3")).toBe("-3,5");
  });

  it("types a price with its decimals", () => {
    expect(run(["1", "5", "0", "mark", "2", "5"])).toBe("150,25");
    expect(run(["1", "mark", "5"], "", ".")).toBe("1.5");
  });
  it("takes one decimal mark, whichever of the two is there", () => {
    expect(run(["mark", "3"], "1,5")).toBe("1,53");
    expect(run(["mark"], "134.2")).toBe("134.2");
  });
  it("starts a fraction with its zero, and drops one that leads", () => {
    expect(run(["mark", "5"])).toBe("0,5");
    expect(run(["0", "0", "7"])).toBe("7");
  });
  it("types and deletes at the caret, not at the end", () => {
    expect(press("150", 1, 1, "2", ",")).toEqual({ text: "1250", at: 2 });
    expect(press("1250", 2, 2, "delete", ",")).toEqual({ text: "150", at: 1 });
  });
  it("replaces what is selected", () => {
    expect(press("167,82", 0, 6, "9", ",")).toEqual({ text: "9", at: 1 });
    expect(press("167,82", 0, 6, "delete", ",")).toEqual({ text: "", at: 0 });
  });
  it("has nothing to delete before the first figure", () => {
    expect(press("150", 0, 0, "delete", ",")).toBeNull();
  });
});

describe("typed figures", () => {
  it("never come to more units than are held", () => {
    for (const held of [0.12345678, 1.23456789, 31.7413, 20, 0.1 + 0.2, 0.0000004])
      expect(amount(typed(held)) - held).toBeLessThan(1e-9);
    expect(typed(0.12345678)).toBe("0.12345678");
    expect(typed(0.0000004)).toBe("0.0000004");
    expect(typed(20)).toBe("20");
    expect(typed(1234567.89)).toBe("1234567.89");
    expect(typed(1234567.89, 1)).toBe("1234567.9");
    expect(typed(0.1 + 0.2)).toBe("0.3");
  });
  it("are written in the language's mark and read back", () => {
    expect(decimalMark("es")).toBe(",");
    expect(decimalMark("en")).toBe(".");
    expect(typed(31.7413, 10, "es")).toBe("31,7413");
    expect(amount(typed(1234.5, 10, "es"))).toBe(1234.5);
    expect(amount(",")).toBeNaN();
  });
  it("keep a price under one unit readable", () => {
    expect(typedPrice(0.0123456)).toBe("0.01235");
    expect(typedPrice(0.00001234)).toBe("0.00001234");
    expect(typedPrice(159.429)).toBe("159.43");
  });
});
