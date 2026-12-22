import { describe, expect, it } from "vitest";

import { readKept, writeKept } from "./welcomeKeep";

function memory() {
  const data = new Map<string, string>();
  return {
    getItem: (k: string) => data.get(k) ?? null,
    setItem: (k: string, v: string) => void data.set(k, v),
    removeItem: (k: string) => void data.delete(k),
  };
}

const place = {
  at: "horizon",
  source: "friend",
  name: "Ana",
  birth: "1985-03-09",
  uses: false,
  which: "",
  risk: "balanced",
  horizon: "",
  knowledge: "advanced",
  focus: ["tech", "etf"],
  constraints: [],
  notes: "Anclarme al precio de compra.",
};

describe("the first-run wizard's kept place", () => {
  it("brings back the screen and the answers picked", () => {
    const store = memory();
    writeKept(place, store);
    expect(readKept(store)).toEqual(place);
  });

  it("forgets it once the wizard ended", () => {
    const store = memory();
    writeKept(place, store);
    writeKept(null, store);
    expect(readKept(store)).toBeNull();
  });

  it("reads nothing kept, garbage or a broken store as a fresh start", () => {
    expect(readKept(memory())).toBeNull();
    const store = memory();
    store.setItem("ag-welcome", "{not json");
    expect(readKept(store)).toBeNull();
    store.setItem("ag-welcome", JSON.stringify({ risk: "high" }));
    expect(readKept(store)).toBeNull();
    const broken = {
      getItem: () => {
        throw new Error("blocked");
      },
      setItem: () => {
        throw new Error("blocked");
      },
      removeItem: () => undefined,
    };
    expect(readKept(broken)).toBeNull();
    expect(() => writeKept(place, broken)).not.toThrow();
  });

  it("drops fields of the wrong shape instead of trusting them", () => {
    const store = memory();
    store.setItem(
      "ag-welcome",
      JSON.stringify({ at: "focus", uses: "yes", focus: ["tech", 3], risk: 1 }),
    );
    expect(readKept(store)).toEqual({
      at: "focus",
      source: "",
      uses: null,
      notes: "",
      which: "",
      risk: "",
      horizon: "",
      knowledge: "",
      focus: ["tech"],
      constraints: [],
    });
  });
});
