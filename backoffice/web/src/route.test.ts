import { describe, expect, it } from "vitest";

import { href, parse } from "./route.ts";

describe("route", () => {
  it("reads back what it writes", () => {
    expect(parse(href("cuentas", "attention"))).toEqual({
      tab: "cuentas",
      filter: "attention",
    });
    expect(parse(href("salud"))).toEqual({ tab: "salud", filter: "all" });
  });

  it("falls back to the summary with every account", () => {
    for (const hash of ["", "#", "#nope", "#nope/nope"])
      expect(parse(hash)).toEqual({ tab: "resumen", filter: "all" });
  });
});
