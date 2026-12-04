import { describe, expect, it } from "vitest";
import { ALL_TIPS, nextTip, poolFor } from "./tips";

function memoryStorage(): Storage {
  const data = new Map<string, string>();
  return {
    get length() {
      return data.size;
    },
    clear: () => data.clear(),
    getItem: (k) => data.get(k) ?? null,
    key: (i) => [...data.keys()][i] ?? null,
    removeItem: (k) => void data.delete(k),
    setItem: (k, v) => void data.set(k, v),
  };
}

describe("nextTip", () => {
  it("goes through a kind's whole pool before repeating a line", () => {
    const store = memoryStorage();
    const pool = poolFor("activity.insiders");
    const shown = pool.map(() => nextTip("activity.insiders", store));
    expect(new Set(shown)).toEqual(new Set(pool));
    expect(nextTip("activity.insiders", store)).toBe(pool[0]);
  });

  it("keeps what another kind's wait already showed", () => {
    const store = memoryStorage();
    const first = nextTip("activity.book", store);
    nextTip("activity.pulse", store);
    expect(nextTip("activity.book", store)).not.toBe(first);
  });

  it("draws on every line for a wait with no pool of its own", () => {
    expect(poolFor("activity.other")).toEqual(ALL_TIPS);
    expect(new Set(ALL_TIPS).size).toBe(ALL_TIPS.length);
  });

  it("still gives a line when storage throws", () => {
    const broken = {
      getItem: () => {
        throw new Error("denied");
      },
    } as unknown as Storage;
    expect(nextTip("activity.prices", broken)).toBe(poolFor("activity.prices")[0]);
  });
});
