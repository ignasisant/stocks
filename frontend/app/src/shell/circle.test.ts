import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ApiError } from "./api";
import {
  ALL,
  PERCENT,
  dropJoin,
  errorKey,
  facetsOf,
  isAddress,
  joinLink,
  pendingJoin,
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
