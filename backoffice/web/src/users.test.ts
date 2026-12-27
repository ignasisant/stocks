import { describe, expect, it } from "vitest";

import type { User } from "./api.ts";
import { age, ago, countryName, lastDays } from "./format.ts";
import { groupTimeline } from "./timeline.ts";
import { counts, mainDevice, reasons, sectionTotals, toCsv, visible } from "./users.ts";

const NOW = Date.parse("2026-12-03T12:00:00Z");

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

const ana = user({
  id: "ana",
  label: "ana@example.com",
  last_active: "2026-12-03T10:00:00Z",
  active_days_7: 3,
  chats: 4,
  import: { at: "2026-11-01T00:00:00Z", broker: "degiro", rows: 10 },
});
const bob = user({
  id: "bob",
  label: "bob@example.com",
  last_active: "2026-11-01T00:00:00Z",
});
const gone = user({
  id: "old_slug",
  label: "old_slug",
  gone: true,
  deleted: true,
  chats: 9,
});
const never = user({ id: "eve", label: "eve@example.com" });

describe("visible", () => {
  const all = [bob, gone, ana, never];

  it("sorts by last use, never-seen last", () => {
    const rows = visible(all, "all", "", { key: "last_active", desc: true }, NOW);
    expect(rows.map((u) => u.id)).toEqual(["ana", "bob", "eve", "old_slug"]);
  });

  it("filters active this week", () => {
    expect(visible(all, "active7", "", { key: "label", desc: false }, NOW)).toEqual([
      ana,
    ]);
  });

  it("never-imported leaves out deleted accounts", () => {
    const ids = visible(all, "noImport", "", { key: "label", desc: false }, NOW).map(
      (u) => u.id,
    );
    expect(ids).toEqual(["bob", "eve"]);
  });

  it("dormant counts quiet and never-seen accounts, not deleted ones", () => {
    expect(counts(all, NOW)).toMatchObject({
      all: 4,
      active7: 1,
      noImport: 2,
      dormant: 2,
    });
  });

  it("searches who the account is and what it brought, accents or not", () => {
    const eva = user({
      id: "eva",
      label: "eva@x.com",
      name: "Eva Peña",
      country: "ES",
    });
    const by = { key: "label", desc: false } as const;
    for (const q of ["pena", "ESPANA", "eva@"])
      expect(visible([eva, ana], "all", q, by, NOW)).toEqual([eva]);
    expect(visible([eva, ana], "all", "degiro", by, NOW)).toEqual([ana]);
  });

  it("searches the e-mail", () => {
    expect(visible(all, "all", " BOB", { key: "label", desc: false }, NOW)).toEqual([
      bob,
    ]);
  });
});

describe("format", () => {
  it("says how long ago", () => {
    expect(ago("2026-12-03T11:59:30Z", NOW)).toBe("ahora");
    expect(ago("2026-12-03T09:00:00Z", NOW)).toBe("hace 3 h");
    expect(ago("2026-12-02T09:00:00Z", NOW)).toBe("ayer");
    expect(ago("", NOW)).toBe("—");
  });

  it("lists the window's days oldest first", () => {
    const days = lastDays("2026-12-03", 30);
    expect(days).toHaveLength(30);
    expect(days[0]).toBe("2026-11-04");
    expect(days.at(-1)).toBe("2026-12-03");
  });
});

describe("test accounts", () => {
  const demo = user({ id: "jane", label: "jane@example.com", test: true, chats: 3 });

  it("stay out of every list but their own", () => {
    const all = [ana, demo];
    const by = { key: "label", desc: false } as const;
    expect(visible(all, "all", "", by, NOW)).toEqual([ana]);
    expect(visible(all, "noImport", "", by, NOW)).toEqual([]);
    expect(visible(all, "tests", "", by, NOW)).toEqual([demo]);
    expect(counts(all, NOW)).toMatchObject({ all: 1, tests: 1 });
  });
});

describe("an account the local copy lacks", () => {
  // Folders read from a stale copy: missing is not deleted, the logs still speak.
  const lacking = { gone: true, deleted: false };
  const fresh = user({
    ...lacking,
    id: "fresh",
    first_seen: "2026-11-25T00:00:00Z",
    last_active: "2026-11-10T00:00:00Z",
  });
  const old = user({ ...lacking, id: "old", estimated: true });
  const logged = user({
    ...lacking,
    id: "logged",
    first_seen: "2026-11-25T00:00:00Z",
    imports: [{ ts: "2026-11-26T00:00:00Z", broker: "degiro", first: true }],
  });

  it("still counts as dormant and, signed up in the window, as never imported", () => {
    const by = { key: "label", desc: false } as const;
    const ids = (f: "noImport" | "dormant") =>
      visible([fresh, old, logged], f, "", by, NOW).map((u) => u.id);
    expect(ids("noImport")).toEqual(["fresh"]);
    expect(ids("dormant").sort()).toEqual(["fresh", "logged", "old"]);
    expect(reasons(fresh, NOW).map((r) => r.id)).toEqual(["noImport"]);
  });
});

describe("reasons", () => {
  const ids = (u: User) => reasons(u, NOW).map((r) => r.id);

  it("a recent signup with no book", () => {
    expect(ids(user({ first_seen: "2026-11-25T00:00:00Z" }))).toEqual(["noImport"]);
    // Old accounts or ones whose ledger came in some other way are not.
    expect(ids(user({ first_seen: "2026-09-01T00:00:00Z" }))).toEqual([]);
    expect(
      ids(
        user({
          first_seen: "2026-11-25T00:00:00Z",
          book: { transactions: 4, positions: 2, tickers: [] },
        }),
      ),
    ).toEqual([]);
  });

  it("a file that failed, whether or not it was imported anyway", () => {
    const import_error = {
      ts: "2026-12-02T10:00:00Z",
      broker: "llm",
      imported: 1467,
      flagged: 186,
      rejected: 0,
      skipped: 89,
    };
    const fresh = user({ first_seen: "2026-12-02T00:00:00Z", import_error });
    expect(ids(fresh)).toEqual(["importError"]);
    expect(
      ids({ ...fresh, book: { transactions: 9, positions: 2, tickers: [] } }),
    ).toEqual(["importError"]);
    expect(reasons(fresh, NOW)[0]?.hint).toContain("186 con avisos");
    expect(
      ids(user({ import_error: { ...import_error, ts: "2026-11-01T00:00:00Z" } })),
    ).toEqual([]);
  });

  it("a regular going quiet", () => {
    const fading = user({ active_days_30: 6, last_active: "2026-11-24T10:00:00Z" });
    expect(ids(fading)).toEqual(["fading"]);
    expect(ids({ ...fading, last_active: "2026-12-01T10:00:00Z" })).toEqual([]);
  });

  it("a recent thumbs down", () => {
    const r = {
      vote: "down",
      reason: "wrong",
      text: "",
      question: "q",
      answer: "a",
      provider: "",
    };
    expect(ids(user({ ratings: [{ ...r, ts: "2026-11-30T10:00:00+00:00" }] }))).toEqual(
      ["downvote"],
    );
    expect(ids(user({ ratings: [{ ...r, ts: "2026-10-01T10:00:00+00:00" }] }))).toEqual(
      [],
    );
  });

  it("never for tests or deleted accounts", () => {
    const fresh = { first_seen: "2026-11-25T00:00:00Z" };
    expect(ids(user({ ...fresh, test: true }))).toEqual([]);
    expect(ids(user({ ...fresh, gone: true, deleted: true }))).toEqual([]);
  });
});

describe("toCsv", () => {
  it("quotes what needs quoting and defuses formulas", () => {
    const csv = toCsv([user({ id: "a", email: '=HYPERLINK("x"),y', chats: 2 })]);
    const [head, row] = csv.trim().split("\r\n");
    expect(head?.startsWith("email,id,nombre,")).toBe(true);
    expect(row?.startsWith(`"'=HYPERLINK(""x""),y",a,`)).toBe(true);
  });
});

describe("profile", () => {
  it("counts whole years, the birthday included", () => {
    expect(age("1983-12-03", NOW)).toBe(43);
    expect(age("1983-12-04", NOW)).toBe(42);
    expect(age("", NOW)).toBeNull();
    expect(age("nope", NOW)).toBeNull();
  });

  it("names a country and survives a bad code", () => {
    expect(countryName("ES")).toBe("España");
    expect(countryName("?")).toBe("?");
  });

  it("takes the last device seen that has a name", () => {
    const d = { sessions: 1, created: 0, seen: 0 };
    const devices = [
      { ...d, device: "" },
      { ...d, device: "Safari · iOS" },
    ];
    expect(mainDevice(user({ devices }))).toBe("Safari · iOS");
    expect(mainDevice(user({}))).toBe("");
  });
});

describe("sectionTotals", () => {
  it("adds up the real accounts, most visited first", () => {
    const users = [
      user({ pages: { "/home": 2, "/ticker": 5 } }),
      user({ pages: { "/home": 4 } }),
      user({ pages: { "/home": 100 }, test: true }),
    ];
    expect(sectionTotals(users)).toEqual([
      { page: "/home", visits: 6, accounts: 2 },
      { page: "/ticker", visits: 5, accounts: 1 },
    ]);
  });
});

describe("groupTimeline", () => {
  const ev = (ts: string, event: string, page = "") => ({ ts, event, page });

  it("folds repeats per day and names the sections", () => {
    const groups = groupTimeline(
      [
        ev("2026-12-03T11:00:00Z", "app.launch", "/ticker"),
        ev("2026-12-03T10:00:00Z", "app.launch", "/home"),
        ev("2026-12-03T09:00:00Z", "app.launch", "/ticker"),
        ev("2026-12-03T08:00:00Z", "chat.answered"),
        ev("2026-12-02T09:00:00Z", "app.launch", "/home"),
        ev("2026-11-20T09:00:00Z", "auth.signup"),
      ],
      { "/home": "Inicio", "/ticker": "Ticker" },
      NOW,
    );
    expect(groups.map((g) => g.title.slice(0, 4))).toEqual(["Hoy", "Ayer", "Vier"]);
    const [launch, chat] = groups[0]?.entries ?? [];
    expect(launch).toMatchObject({
      count: 3,
      first: "2026-12-03T09:00:00Z",
      last: "2026-12-03T11:00:00Z",
      details: ["Ticker", "Inicio"],
    });
    expect(chat?.label).toBe("Pregunta a la IA");
  });
});
