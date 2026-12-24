import { describe, expect, it } from "vitest";

import type { User, Wizard } from "./api.ts";
import { bookOutcome, screens, wizardOutcome } from "./signups.ts";

const wizard = (over: Partial<Wizard>): Wizard => ({
  state: "done",
  at: "notes",
  shown: ["lang", "notes"],
  skipped: [],
  ...over,
});

const user = (over: Partial<User>): User =>
  ({
    book: { transactions: 0, positions: 0, tickers: [] },
    import: null,
    imports: [],
    uploads: 0,
    entry: [],
    pages: {},
    wizard: null,
    ...over,
  }) as User;

describe("signups", () => {
  it("says how the wizard ended, and where", () => {
    expect(wizardOutcome(null).tone).toBe("none");
    expect(wizardOutcome(wizard({})).text).toBe("Terminado");
    expect(wizardOutcome(wizard({ skipped: ["notes"] })).text).toContain("1 sin");
    expect(wizardOutcome(wizard({ state: "left", at: "risk" })).text).toBe(
      "Lo dejó en «Pérdida que aguanta»",
    );
    expect(wizardOutcome(wizard({ state: "skipped", at: "you" })).text).toContain(
      "saltó",
    );
  });

  it("takes the furthest step towards a book", () => {
    const pages = { "/import": 1 };
    expect(bookOutcome(user({})).text).toBe("No abrió Importar");
    expect(bookOutcome(user({ pages })).text).toContain("no subió");
    expect(bookOutcome(user({ pages, uploads: 2 })).tone).toBe("down");
    const book = { transactions: 3, positions: 1, tickers: ["A"] };
    expect(bookOutcome(user({ pages, uploads: 2, book })).text).toBe(
      "Escribió sus posiciones",
    );
    const by = (broker: string) => [{ ts: "", broker, first: true }];
    expect(bookOutcome(user({ book, imports: by("manual") })).text).toContain(
      "Escribió",
    );
    expect(bookOutcome(user({ book, imports: by("revolut") })).text).toBe("Importó");
  });

  it("reads the first screen's choices, the furthest one first", () => {
    const said = (...entry: User["entry"]) => bookOutcome(user({ entry })).text;
    expect(said("gate")).toContain("no siguió");
    expect(said("gate", "lite")).toContain("aún no invierte");
    expect(said("gate", "later")).toContain("a mano");
    expect(said("gate", "later", "type")).toContain("no guardó");
    const book = { transactions: 2, positions: 2, tickers: ["A", "B"] };
    const typed = { at: "", broker: "manual", rows: 2 };
    expect(bookOutcome(user({ book, import: typed })).text).toContain("Escribió");
  });

  it("counts each screen, only those someone was shown", () => {
    const rows = screens([
      user({ wizard: wizard({ skipped: ["notes"] }) }),
      user({ wizard: wizard({ state: "left", at: "lang", shown: ["lang"] }) }),
      user({}),
    ]);
    expect(rows.map((r) => [r.id, r.shown, r.skipped, r.left])).toEqual([
      ["lang", 2, 0, 1],
      ["notes", 1, 1, 0],
    ]);
  });
});
