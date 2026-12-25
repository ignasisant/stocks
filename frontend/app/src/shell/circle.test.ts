import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ApiError } from "./api";
import {
  ALL,
  PERCENT,
  dropJoin,
  errorKey,
  cutKey,
  facetsOf,
  hueOf,
  isAddress,
  joinLink,
  pendingJoin,
  peopleOf,
  presetOf,
  seesKey,
  shortDate,
  summaryKey,
  youSeeKey,
} from "./circle";

describe("what a cut says it shows", () => {
  it("names the three shapes", () => {
    expect(summaryKey(PERCENT)).toBe("circle.shows_pct");
    expect(summaryKey(ALL)).toBe("circle.shows_all");
    expect(
      summaryKey({ composition: "count", performance: true, amounts: false }),
    ).toBe("circle.shows_count");
  });

  it("never offers amounts without the names", () => {
    const hand = { composition: "count", performance: true, amounts: true } as const;
    expect(facetsOf("custom", hand).amounts).toBe(false);
    expect(facetsOf("custom", hand).performance).toBe(false);
    expect(facetsOf("custom", { ...hand, composition: "weights" }).amounts).toBe(true);
  });

  it("falls back to the safe preset for a word it does not know", () => {
    expect(presetOf("everything")).toBe("percent");
    expect(presetOf("all")).toBe("all");
  });
});

describe("the words for a refusal", () => {
  const refused = (detail: string, status = 422) => new ApiError(status, detail);
  it("matches the server's sentences to catalog keys", () => {
    expect(errorKey(refused("that is not an email address"))).toBe(
      "circle.err_address",
    );
    expect(errorKey(refused("that is your own address"))).toBe("circle.err_self");
    expect(errorKey(refused("at most 20 people"))).toBe("circle.err_full");
    expect(errorKey(refused("unknown preset"))).toBe("circle.err_preset");
    expect(errorKey(refused("too many requests", 429))).toBe("circle.err_rate");
  });
  it("says offline for a call that never arrived, generic for the rest", () => {
    expect(errorKey(new Error("net"))).toBe("common.offline");
    expect(errorKey(refused("boom", 500))).toBe("circle.err_generic");
  });
});

describe("what counts as an address", () => {
  it("takes ordinary addresses, any case, with stray spaces", () => {
    for (const ok of [
      "Ana@Example.COM",
      " a.b+tag@sub.example.co.uk ",
      "o'neil@example.org",
    ]) {
      expect(isAddress(ok)).toBe(true);
    }
  });
  it("refuses what the server refuses", () => {
    const bad = [
      "",
      "a@b.",
      "a@.com",
      "a@b..c",
      "a..b@c.com",
      ".a@c.com",
      "a@-b.com",
      "a@b.c",
      "a b@c.com",
      "<x>@c.com",
      "a@b@c.com",
      "a/b@c.com",
      "ñ@c.com",
      "x".repeat(65) + "@c.com",
    ];
    for (const raw of bad) expect(isAddress(raw), raw).toBe(false);
  });
});

describe("an invitation link's token", () => {
  const TOKEN = "abcdefghijklmnopqrstuvwxyz012345";
  const store = new Map<string, string>();
  const bar = { href: "" };
  const calls: string[] = [];

  const open = (href: string) => {
    bar.href = href;
    calls.length = 0;
    vi.stubGlobal("window", {
      location: {
        get href() {
          return bar.href;
        },
      },
      history: {
        state: null,
        replaceState: (_s: unknown, _t: string, url: URL) => {
          bar.href = url.toString();
          calls.push(url.toString());
        },
      },
    });
  };

  beforeEach(() => {
    store.clear();
    vi.stubGlobal("sessionStorage", {
      getItem: (k: string) => store.get(k) ?? null,
      setItem: (k: string, v: string) => void store.set(k, v),
      removeItem: (k: string) => void store.delete(k),
    });
  });
  afterEach(() => vi.unstubAllGlobals());

  it("is handed out in the fragment, never the query", () => {
    expect(joinLink("https://x.test", TOKEN)).toBe(
      `https://x.test/shared#join=${TOKEN}`,
    );
  });

  it("is kept for the tab and taken out of the address bar", () => {
    open(`https://x.test/shared#join=${TOKEN}`);
    expect(pendingJoin()).toBe(TOKEN);
    expect(bar.href).toBe("https://x.test/shared");
    expect(store.get("ts_join")).toBe(TOKEN);
  });

  it("survives the trip through sign-in, where the address no longer has it", () => {
    open(`https://x.test/shared#join=${TOKEN}`);
    pendingJoin();
    open("https://x.test/shared");
    expect(pendingJoin()).toBe(TOKEN);
  });

  it("is also lifted out of a query, for a link handed out before", () => {
    open(`https://x.test/shared?join=${TOKEN}&lang=es`);
    expect(pendingJoin()).toBe(TOKEN);
    expect(bar.href).toBe("https://x.test/shared?lang=es");
  });

  it("keeps nothing that is not a token, and forgets once dropped", () => {
    open("https://x.test/shared#join=short");
    expect(pendingJoin()).toBe("");
    open(`https://x.test/shared#join=${TOKEN}`);
    pendingJoin();
    dropJoin();
    expect(pendingJoin()).toBe("");
  });
});

describe("the words on a row", () => {
  it("says what each cut lets them see", () => {
    expect(seesKey(PERCENT, "percent")).toBe("circle.sees_pct");
    expect(seesKey(ALL, "all")).toBe("circle.sees_all");
    expect(seesKey({ ...PERCENT, composition: "count" }, "custom")).toBe(
      "circle.sees_count",
    );
    expect(seesKey({ ...PERCENT, performance: false }, "custom")).toBe(
      "circle.sees_custom",
    );
  });
  it("says it to the reader on their side", () => {
    expect(youSeeKey(PERCENT, "percent")).toBe("circle.you_pct");
    expect(youSeeKey(ALL, "all")).toBe("circle.you_all");
  });
  it("writes a short date, or nothing", () => {
    expect(shortDate("2026-12-12T10:00:00Z", "en")).toBe("Dec 12");
    expect(shortDate(null, "en")).toBe("");
    expect(shortDate("nonsense", "en")).toBe("");
  });
});

describe("the two directions, one row a person", () => {
  const grant = (
    id: string,
    viewer: string | null,
    status: string,
    created = "2026-12-01",
  ) => ({ id, viewer, preset: "percent", facets: PERCENT, status, created }) as never;
  const offer = (id: string, owner: string, status: string, created = "2026-12-01") =>
    ({ id, owner, preset: "all", facets: ALL, status, created }) as never;

  it("joins what I give and what I am given by address, case ignored", () => {
    const rows = peopleOf(
      [grant("g1", "Bea@Sample.Test", "accepted")],
      [offer("o1", "bea@sample.test", "accepted")],
    );
    expect(rows).toHaveLength(1);
    expect(rows[0]?.out?.id).toBe("g1");
    expect(rows[0]?.inn?.id).toBe("o1");
  });

  it("keeps a person who is on one side only", () => {
    const rows = peopleOf(
      [grant("g1", "out@sample.test", "pending")],
      [offer("o1", "in@sample.test", "accepted")],
    );
    expect(rows.map((p) => [p.email, !!p.inn, !!p.out])).toEqual([
      ["in@sample.test", true, false],
      ["out@sample.test", false, true],
    ]);
  });

  it("leaves a link nobody took out of the people", () => {
    expect(
      peopleOf([grant("g1", null, "open"), grant("g2", null, "expired")], []),
    ).toEqual([]);
  });

  it("shows the live row when one address has two", () => {
    const rows = peopleOf(
      [
        grant("old", "bea@sample.test", "pending", "2026-12-01"),
        grant("live", "bea@sample.test", "accepted", "2026-11-01"),
      ],
      [],
    );
    expect(rows[0]?.out?.id).toBe("live");
  });

  it("puts an invitation waiting on me first", () => {
    const rows = peopleOf(
      [],
      [
        offer("o1", "ana@sample.test", "accepted"),
        offer("o2", "zoe@sample.test", "pending"),
      ],
    );
    expect(rows.map((p) => p.email)).toEqual(["zoe@sample.test", "ana@sample.test"]);
  });

  it("names a cut and gives an address a steady colour", () => {
    expect(cutKey(PERCENT, "percent")).toBe("circle.cut_pct");
    expect(cutKey(ALL)).toBe("circle.cut_all");
    expect(hueOf("bea@sample.test")).toBe(hueOf("bea@sample.test"));
    expect(hueOf("bea@sample.test")).toBeLessThan(360);
  });
});
