import { describe, expect, it } from "vitest";

import { href, parse } from "./route.ts";

describe("route", () => {
  it("reads back what it writes", () => {
    expect(parse(href("cuentas", "attention"))).toEqual({
      tab: "cuentas",
      filter: "attention",
      user: null,
    });
    expect(parse(href("salud"))).toEqual({ tab: "salud", filter: "all", user: null });
  });

  it("keeps the open account, on any tab", () => {
    for (const user of ["ana_x_com_1a2b", "raro&u=ñ/?"])
      expect(parse(href("ia", "all", user))).toEqual({
        tab: "ia",
        filter: "all",
        user,
      });
  });

  it("falls back to the summary with every account", () => {
    for (const hash of ["", "#", "#nope", "#nope/nope"])
      expect(parse(hash)).toEqual({ tab: "resumen", filter: "all", user: null });
  });
});
