import { describe, expect, it } from "vitest";

import { dropDraft, readDraft, writeDraft } from "./draft";

function memory() {
  const data = new Map<string, string>();
  return {
    getItem: (k: string) => data.get(k) ?? null,
    setItem: (k: string, v: string) => void data.set(k, v),
    removeItem: (k: string) => void data.delete(k),
  };
}

describe("unsaved text kept across a reload", () => {
  it("reads back what was written under the same key", () => {
    const store = memory();
    writeDraft("notes", "Anclarme al precio de compra", store);
    expect(readDraft<string>("notes", store)).toBe("Anclarme al precio de compra");
  });

  it("keeps an object draft whole", () => {
    const store = memory();
    writeDraft("profile", { risk: "balanced", notes: "ahorro" }, store);
    expect(readDraft<{ risk: string; notes: string }>("profile", store)).toEqual({
      risk: "balanced",
      notes: "ahorro",
    });
  });

  it("keeps drafts under different keys apart", () => {
    const store = memory();
    writeDraft("notes", "a", store);
    writeDraft("profile", "b", store);
    expect(readDraft<string>("notes", store)).toBe("a");
    expect(readDraft<string>("profile", store)).toBe("b");
  });

  it("forgets the draft once dropped", () => {
    const store = memory();
    writeDraft("notes", "a", store);
    dropDraft("notes", store);
    expect(readDraft<string>("notes", store)).toBeNull();
  });

  it("reads nothing kept, garbage or a broken store as no draft", () => {
    expect(readDraft<string>("notes", memory())).toBeNull();
    const store = memory();
    store.setItem("ag-draft:notes", "{not json");
    expect(readDraft<string>("notes", store)).toBeNull();
    expect(readDraft<string>("notes", null)).toBeNull();
  });
});
