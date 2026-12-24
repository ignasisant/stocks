import { describe, expect, it } from "vitest";

import type { Fault, Snapshot, User } from "./api.ts";
import { faultText, places, serious, tally } from "./faults.ts";
import { mailto } from "./mail.ts";
import { news, newsSince } from "./news.ts";
import { bookOutcome } from "./signups.ts";
import { cameBack, matches, reasons } from "./users.ts";

const NOW = Date.parse("2026-12-20T12:00:00Z");

function user(over: Partial<User>): User {
  return {
    id: "x",
    setup: null,
    email: "",
    label: "x",
    test: false,
    guessed: false,
    pseudonym: false,
    first_seen: "2026-10-01T00:00:00Z",
    estimated: false,
    source: "",
    heard: "",
    name: "",
    birth: "",
    country: "",
    country_from: "",
    timezone: "",
    currency: "",
    language: "",
    last_login: "",
    devices: [],
    push: 0,
    import: null,
    book: { transactions: 0, positions: 0, tickers: [] },
    gone: false,
    deleted: false,
    last_active: "",
    active_days_7: 0,
    active_days_30: 0,
    active_days: [],
    launches: 0,
    uploads: 0,
    entry: [],
    wizard: null,
    joined: false,
    chats: 0,
    tokens: 0,
    usd: 0,
    unpriced: 0,
    imports: [],
    import_error: null,
    pages: {},
    ai_by_day: [],
    timeline: [],
    thumbs_up: 0,
    thumbs_down: 0,
    feedback: [],
    ratings: [],
    ...over,
  };
}

const lost = (n: number, ts = "2026-12-19T22:22:00Z"): Fault[] =>
  Array.from({ length: n }, () => ({ ts, kind: "network" as const, what: "/guide" }));

const faults = (recent: Fault[], slow = 0): User["faults"] => ({
  slow,
  ...tally(recent),
  recent,
});

const fresh = {
  first_seen: "2026-12-18T10:00:00Z",
  email: "ana@x.es",
  label: "ana@x.es",
};
const ids = (u: User) => reasons(u, NOW).map((r) => r.id);

describe("faults", () => {
  it("asks for a look after a bad visit, not after one lost call or slow ones", () => {
    const old = { book: { transactions: 3, positions: 1, tickers: [] } };
    expect(ids(user({ ...old, faults: faults(lost(3)) }))).toEqual(["faults"]);
    expect(ids(user({ ...old, faults: faults(lost(2), 90) }))).toEqual([]);
    expect(
      ids(user({ ...old, faults: faults(lost(8, "2026-12-01T10:00:00Z")) })),
    ).toEqual([]);
    expect(ids(user({ ...old, faults: null }))).toEqual([]);
    expect(ids(user({ ...old, id: "owner", faults: faults(lost(9)) }))).toEqual([]);
    expect(serious([{ ts: "", kind: "error", what: "home" }])).toBe(true);
  });

  it("says what and where", () => {
    expect(faultText({ network: 8, error: 1 })).toBe(
      "8 llamadas sin conexión · 1 error de la página",
    );
    expect(places(lost(2))).toEqual([{ what: "/guide", kind: "network", n: 2 }]);
  });
});

describe("follow-up", () => {
  it("settles what came up before the mark and nothing after it", () => {
    const at = (handled: string) =>
      user({ ...fresh, faults: faults(lost(8)), followup: { handled, note: "" } });
    expect(ids(at(""))).toEqual(["noImport", "faults"]);
    expect(ids(at("2026-12-19T10:00:00Z"))).toEqual(["faults"]);
    expect(ids(at("2026-12-20T10:00:00Z"))).toEqual([]);
    expect(matches(at("2026-12-20T10:00:00Z"), "handled", NOW)).toBe(true);
    expect(matches(at(""), "handled", NOW)).toBe(false);
  });

  it("knows who came back", () => {
    const followup = { handled: "2026-12-19T10:00:00Z", note: "" };
    expect(cameBack(user({ followup, last_active: "2026-12-19T11:00:00Z" }))).toBe(
      true,
    );
    expect(cameBack(user({ followup, last_active: "2026-12-18T11:00:00Z" }))).toBe(
      false,
    );
    expect(cameBack(user({ last_active: "2026-12-19T11:00:00Z" }))).toBe(false);
  });

  it("drafts the e-mail in their language, about what happened", () => {
    const u = user({ ...fresh, name: "Ana Pérez", email: "ana+x@x.es" });
    const url = mailto(u, reasons(u, NOW));
    expect(url.startsWith("mailto:ana%2Bx%40x.es?subject=")).toBe(true);
    const text = decodeURIComponent(url);
    expect(text).toContain("Hola Ana,");
    expect(text).toContain("aún no tienes tu cartera");
    const failed = { ...u, faults: faults(lost(8)) };
    expect(decodeURIComponent(mailto(failed, reasons(failed, NOW)))).toContain(
      "la app te ha dado fallos",
    );
    expect(decodeURIComponent(mailto({ ...u, language: "en" }, []))).toContain(
      "Hi Ana,",
    );
    expect(mailto(user({}), [])).toBe("");
  });
});

describe("news", () => {
  const snap = (users: User[], seen = "") => ({ users, seen }) as unknown as Snapshot;

  it("starts at the last mark, or a week back the first time", () => {
    expect(newsSince(snap([]), NOW)).toBe(NOW - 7 * 864e5);
    const at = "2026-12-19T00:00:00Z";
    expect(newsSince(snap([], at), NOW)).toBe(Date.parse(at));
  });

  it("tells each account once, only what is new, newest first", () => {
    const since = Date.parse("2026-12-19T00:00:00Z");
    const ana = user({
      ...fresh,
      id: "ana",
      imports: [
        { ts: "2026-12-18T10:00:00Z", broker: "degiro", first: true },
        { ts: "2026-12-19T10:00:00Z", broker: "revolut", first: false },
      ],
      faults: faults(lost(8)),
    });
    const leo = user({ id: "leo", first_seen: "2026-12-20T09:00:00Z" });
    const out = news(
      [
        ana,
        leo,
        user({ id: "owner", first_seen: leo.first_seen }),
        user({ id: "old" }),
      ],
      since,
    );
    expect(out.map((n) => n.user.id)).toEqual(["leo", "ana"]);
    expect(out[1]!.items.map((i) => i.text)).toEqual([
      "8 llamadas sin conexión",
      "Importó (revolut)",
    ]);
  });
});

it("someone who wanted to look around first is told apart", () => {
  expect(bookOutcome(user({ entry: ["gate", "look"] })).text).toBe(
    "Quiso mirar antes de importar",
  );
});
