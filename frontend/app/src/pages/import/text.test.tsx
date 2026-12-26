/**
 * `tn` picks a key's `_one` twin only when the catalog has one, and asks
 * without reporting a miss: prod 2026-12-25 logged `i18n.missing
 * import.hold_sum_one` (an ERROR) for a holdings report with one dated line,
 * a key that was never meant to exist in English.
 */

import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";

const catalog: Record<string, string> = {};
const asked: string[] = [];

vi.mock("../../shell/i18n", () => ({
  known: () => false,
  useLang: () => "en",
  useT: () => {
    const t = (key: string, slots?: Record<string, string | number>) => {
      asked.push(key);
      let value = catalog[key] ?? key;
      for (const [name, slot] of Object.entries(slots ?? {})) {
        value = value.replaceAll(`{${name}}`, String(slot));
      }
      return value;
    };
    t.has = (key: string) => Object.hasOwn(catalog, key);
    return t;
  },
}));

const { useVocabulary } = await import("./text");

function Sum({ n }: { n: number }) {
  return <>{useVocabulary().tn("import.hold_sum", n, { total: 3 })}</>;
}

const draw = (n: number) => {
  asked.length = 0;
  return renderToStaticMarkup(<Sum n={n} />);
};

describe("a count's sentence", () => {
  it("uses the plain key for one when there is no _one twin, asking nothing", () => {
    for (const key of Object.keys(catalog)) delete catalog[key];
    catalog["import.hold_sum"] = "{n} of {total} dated";
    expect(draw(1)).toBe("1 of 3 dated");
    expect(asked).toEqual(["import.hold_sum"]);
  });

  it("uses the _one twin when the catalog ships it", () => {
    catalog["import.hold_sum_one"] = "{n} de {total} con fecha";
    expect(draw(1)).toBe("1 de 3 con fecha");
    expect(draw(2)).toBe("2 of 3 dated");
  });
});
