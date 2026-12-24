import { describe, expect, it } from "vitest";
import { holdGate, startNow, screenAt } from "./start";

const none = new URLSearchParams();
const at = (start: "gate" | "lite" | null | undefined, page: string, query = "") =>
  screenAt(start, page, new URLSearchParams(query));

describe("screenAt", () => {
  it("leaves the whole app alone", () => {
    for (const start of [null, undefined])
      for (const page of ["home", "portfolio", "sector"])
        expect(screenAt(start, page, none)).toBe("page");
  });

  it("shows the import wherever a new account lands", () => {
    for (const page of ["home", "today", "portfolio", "import", "watchlist"])
      expect(at("gate", page)).toBe("gate");
  });

  it("lets a new account through to a shared ticker, a lesson and its account", () => {
    expect(at("gate", "ticker", "ticker=AAPL")).toBe("page");
    expect(at("gate", "ticker")).toBe("gate");
    expect(at("gate", "learn", "lesson=x")).toBe("page");
    expect(at("gate", "profile")).toBe("page");
    // A portfolio somebody shared with them, invited before holding any.
    expect(at("gate", "shared")).toBe("page");
    expect(at("lite", "shared")).toBe("page");
  });

  it("opens what needs no book to somebody who does not invest yet", () => {
    expect(at("lite", "home")).toBe("lite");
    for (const page of ["learn", "watchlist", "ticker", "profile", "import"])
      expect(at("lite", page)).toBe("page");
    for (const page of ["portfolio", "today", "review", "plan"])
      expect(at("lite", page)).toBe("locked");
  });
});

it("holds the gate over a commit, and nothing else", () => {
  expect(startNow(undefined)).toBeUndefined();
  holdGate(true);
  expect(startNow(undefined)).toBe("gate");
  expect(startNow("lite")).toBe("lite");
  holdGate(false);
  expect(startNow(undefined)).toBeUndefined();
});
