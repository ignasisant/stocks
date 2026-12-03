/**
 * "Your rules by holding": the tiles count what is left to do, rows keep the
 * server's order (heaviest first), a fund reads "n/a" where a stock reads
 * "missing", and an opened row offers the move a met or stale rule asks for.
 */

import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type {
  Coverage,
  CoverageRow,
  CoverageRule,
  EntryFit,
  Quote,
} from "../../api.gen";
import { Holding, RulesBoard, draftKey, eachStands, tally } from "./JournalRules";

// An opened row reads its rules against the live quote and the buy checklist.
// Each fetch is tagged with its answer, and `useApi` hands that answer back
// as loaded, so a static render shows the row as it reads once both are in.
const live: { quote: Partial<Quote> | null; fit: Partial<EntryFit> | null } = {
  quote: null,
  fit: null,
};
const tagged = <T,>(data: T) => Object.assign(Promise.resolve(data), { data });

vi.mock("../../ui/holdingReads", async (original) => ({
  ...(await original<typeof import("../../ui/holdingReads")>()),
  getQuote: () => tagged(live.quote),
  getEntryFit: () => tagged(live.fit),
}));
vi.mock("../../shell/session", async (original) => ({
  ...(await original<typeof import("../../shell/session")>()),
  useCurrency: () => "EUR",
}));
vi.mock("../../shell/useApi", () => ({
  useApi: (fetcher: () => Promise<unknown> & { data?: unknown }) => ({
    state: "loaded",
    data: fetcher().data ?? null,
    reload: () => {},
  }),
}));

beforeEach(() => {
  vi.stubGlobal("window", {
    location: { pathname: "/", search: "" },
    matchMedia: () => ({ matches: false }),
    addEventListener: () => {},
    removeEventListener: () => {},
  });
});
afterEach(() => {
  vi.unstubAllGlobals();
  live.quote = null;
  live.fit = null;
});

const noop = () => {};

function rule(over: Partial<CoverageRule> = {}): CoverageRule {
  return {
    id: "r1",
    ticker: "AMD",
    rule: "below",
    family: "price",
    side: "exit",
    state: "open",
    since: "2026-10-01",
    level: 95,
    quarters: null,
    pillars: [],
    checked: null,
    last_value: null,
    watch: [],
    flag: null,
    quote: null,
    source: null,
    source_day: null,
    pillar: null,
    verdict: null,
    ...over,
  };
}

const STOCK = ["thesis", "price", "fundamental", "event", "buy"] as const;

function row(over: Partial<CoverageRow> = {}): CoverageRow {
  return {
    ticker: "AMD",
    kind: "stock",
    weight: 0.5,
    status: "ok",
    missing: [],
    applies: [...STOCK],
    rules: [],
    retired: 0,
    ...over,
  };
}

function coverage(rows: CoverageRow[], covered = 0.5): Coverage {
  return {
    rows,
    summary: {
      holdings: rows.length,
      covered,
      hit: 0,
      none: 0,
      gap: 0,
      review: 0,
      ok: 0,
      no_buy: 0,
    },
  };
}

describe("the board", () => {
  const book = coverage([
    row({
      ticker: "NVDA",
      weight: 0.5,
      status: "hit",
      rules: [
        rule({
          id: "a",
          ticker: "NVDA",
          rule: "thesis",
          family: "thesis",
          state: "hit",
        }),
        rule({ id: "b", ticker: "NVDA" }),
      ],
    }),
    row({
      ticker: "AMD",
      weight: 0.3,
      status: "gap",
      missing: ["thesis"],
      rules: [rule({ flag: "drift" })],
    }),
    row({
      ticker: "IWDA.AS",
      kind: "fund",
      weight: 0.2,
      status: "none",
      missing: ["price"],
      applies: ["price", "buy"],
    }),
  ]);

  it("counts what is left to do on tiles that filter", () => {
    const out = renderToStaticMarkup(<RulesBoard coverage={book} reload={noop} />);
    expect(out).toContain("50 %");
    for (const key of ["hit", "none", "gap", "review", "no_buy"]) {
      expect(out).toContain(`journal.cov_${key}`);
    }
    expect(out.match(/aria-pressed="false"/g)).toHaveLength(5);
  });

  it("keeps the heaviest first and drafts the heaviest gap next", () => {
    const out = renderToStaticMarkup(<RulesBoard coverage={book} reload={noop} />);
    const list = out.slice(out.indexOf('class="jc-list"'));
    expect(list.indexOf("NVDA")).toBeLessThan(list.indexOf("AMD"));
    expect(list.indexOf("AMD")).toBeLessThan(list.indexOf("IWDA.AS"));
    expect(list).toContain("journal.cov_lacks");
    expect(out).toContain("journal.cov_next");
    expect(out).toContain('data-cell="miss"');
    expect(out).toContain('data-cell="hit"');
    expect(out).toContain('data-cell="review"');
    // A fund has no thesis to write: not applicable, never missing.
    expect(out).toContain('data-cell="na"');
  });

  it("counts a met rule's missing thesis as a gap, not as done", () => {
    const met = coverage([
      row({
        ticker: "TEP.PA",
        status: "hit",
        missing: ["thesis"],
        rules: [rule({ ticker: "TEP.PA", state: "hit" })],
      }),
    ]);
    const out = renderToStaticMarkup(<RulesBoard coverage={met} reload={noop} />);
    const gap = out.slice(out.indexOf("journal.cov_gap"));
    expect(gap.slice(0, gap.indexOf("</button>"))).toMatch(/>1</);
    expect(out).toContain("journal.cov_next");
  });

  it("says so when nothing is held", () => {
    const out = renderToStaticMarkup(
      <RulesBoard coverage={coverage([])} reload={noop} />,
    );
    expect(out).toContain("journal.cov_empty");
    expect(out).not.toContain("journal.cov_next");
  });
});

describe("an opened row", () => {
  const open = (r: CoverageRow) =>
    renderToStaticMarkup(<Holding row={r} open onToggle={noop} onRetire={noop} />);

  it("puts a met rule first, as a decision to sell, rewrite or retire", () => {
    const out = open(
      row({
        status: "hit",
        rules: [
          rule({
            id: "a",
            rule: "thesis",
            family: "thesis",
            state: "hit",
            pillar: "Cloud demand",
            quote: "Capex guidance cut by a third",
            source: "Reuters",
            source_day: "2026-11-20",
          }),
          rule({ id: "b" }),
        ],
      }),
    );
    expect(out).toContain('aria-expanded="true"');
    const card = out.slice(out.indexOf("jc-x-dec"), out.indexOf("jc-x-cols"));
    expect(card).toContain("journal.cov_status_hit");
    expect(card).toContain("journal.cov_rule_maybe");
    expect(card).toContain("journal.pillar_hit");
    expect(card).toContain("<q>Capex guidance cut by a third</q>");
    expect(card).toContain("Reuters");
    expect(card).toContain("journal.cov_sell");
    expect(card).toContain("journal.cov_rewrite");
    expect(card).toContain("journal.cov_x_retire");
    // The met rule is the card; the list below holds only the open one.
    expect(out.match(/class="ag-jr-rule"/g)?.length).toBe(1);
  });

  it("reads a price rule against the live quote, with its track", () => {
    live.quote = { price: 100, high_52w: 120 };
    const out = open(row({ rules: [rule({ level: 95 })] }));
    expect(out).toContain("ag-jr-track-dot");
    expect(out).toContain("journal.gap_fall");
    expect(out).toContain("journal.read_today");
  });

  it("flags a stale cap and offers to adjust it", () => {
    const out = open(
      row({
        status: "review",
        weight: 0.04,
        rules: [rule({ id: "b", rule: "weight_above", level: 10, flag: "cap" })],
      }),
    );
    expect(out).toContain('data-kind="review"');
    expect(out).toContain("journal.cov_rule_review");
    expect(out).toContain("journal.cov_flag_cap");
    expect(out).toContain("journal.cov_adjust");
    // The weight is known, so the cap gets a track too.
    expect(out).toContain("ag-jr-track-dot");
    // Today's line says what it weighs, not how far it sits under a peak.
    expect(out).toContain("journal.read_weight");
    expect(out).not.toContain("journal.read_drawdown");
  });

  it("asks for what the exit side lacks, and for a buy zone in its own column", () => {
    const out = open(row({ status: "gap", missing: ["thesis"], rules: [rule()] }));
    expect(out).toContain("journal.cov_want");
    expect(out).toContain("journal.cov_x_exit");
    expect(out).toContain("journal.cov_x_buy");
    expect(out).toContain("journal.cov_x_no_buy");
  });

  it("starts a holding with no exit rule in the sell column, not a banner", () => {
    const out = open(row({ status: "none", missing: ["thesis", "price"] }));
    expect(out).not.toContain("jc-want");
    expect(out).toContain("journal.criteria_empty");
  });

  it("closes the add side on the buy checklist, for a stock only", () => {
    live.fit = {
      set: true,
      lines: [{ rule: "pe_fwd_max", level: 30, value: 25, state: "pass", basis: null }],
    };
    expect(open(row())).toContain("ag-jr-check");
    expect(open(row({ kind: "fund", applies: ["price", "buy"] }))).not.toContain(
      "ag-jr-check",
    );
  });

  it("stays folded until asked", () => {
    const out = renderToStaticMarkup(
      <Holding row={row()} open={false} onToggle={noop} onRetire={noop} />,
    );
    expect(out).toContain('aria-expanded="false"');
    expect(out).not.toContain("journal.cov_add_rule");
  });
});

describe("the drafting question", () => {
  it("asks for what is missing, and every exit one opens the rules form", () => {
    expect(draftKey(row({ status: "none", missing: ["thesis", "price"] }))).toBe(
      "journal.criteria_prompt",
    );
    const thesisOnly = rule({ rule: "thesis", family: "thesis" });
    expect(draftKey(row({ status: "gap", missing: ["thesis"], rules: [rule()] }))).toBe(
      "journal.thesis_prompt",
    );
    expect(
      draftKey(row({ status: "gap", missing: ["price"], rules: [thesisOnly] })),
    ).toBe("journal.price_prompt");
    // A buy zone alone is no exit: the whole set is asked for.
    expect(
      draftKey(
        row({ status: "none", missing: ["price"], rules: [rule({ side: "buy" })] }),
      ),
    ).toBe("journal.criteria_prompt");
    expect(draftKey(row({ rules: [rule(), thesisOnly] }))).toBe("journal.entry_prompt");
  });
});

describe("the index's tally", () => {
  it("counts met rules, holdings with no exit rule and the covered share", () => {
    const book = coverage(
      [
        row({
          ticker: "NVDA",
          rules: [rule({ id: "a", state: "hit" }), rule({ id: "b" })],
        }),
        row({ ticker: "MSFT", rules: [rule({ id: "c", side: "buy", family: "buy" })] }),
        row({ ticker: "AAPL" }),
      ],
      0.426,
    );
    expect(tally(book)).toEqual({ rows: 3, hit: 1, bare: 2, covered: 43 });
  });
});

describe("where the rules by holding stand", () => {
  const say = (key: string, vars?: Record<string, string | number>) =>
    `${key}${vars ? JSON.stringify(vars) : ""}`;
  const loaded = (data: Coverage) => ({ state: "loaded" as const, data, reload: noop });

  it("names met rules first, then names with none, then the covered share", () => {
    const hit = row({ ticker: "NVDA", rules: [rule({ state: "hit" })] });
    const bare = row({ ticker: "AAPL" });
    const kept = row({ ticker: "AMD", rules: [rule()] });
    expect(eachStands(say, loaded(coverage([hit, bare])))).toEqual({
      value: 'profile.rules_idx_hit{"n":1}',
      warn: true,
    });
    expect(eachStands(say, loaded(coverage([kept, bare])))).toEqual({
      value: 'profile.rules_idx_bare{"n":1}',
      warn: true,
    });
    expect(eachStands(say, loaded(coverage([kept], 1)))).toEqual({
      value: 'profile.rules_idx_covered{"pct":100}',
    });
  });

  it("says so when nothing is held, and waits while it loads", () => {
    expect(eachStands(say, loaded(coverage([])))).toEqual({
      value: "profile.rules_idx_empty",
    });
    expect(eachStands(say, { state: "loading" })).toEqual({ value: "—" });
  });
});
