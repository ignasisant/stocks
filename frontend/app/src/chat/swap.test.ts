import { describe, expect, it } from "vitest";
import type { Turn } from "./types";
import { answers, unswapped } from "./useChat";

const q = (content: string): Turn =>
  ({ role: "user", content, skills: [], web: [] }) as unknown as Turn;
const a = (content: string, id?: string, error?: string): Turn =>
  ({ role: "assistant", content, id, error, skills: [], web: [] }) as unknown as Turn;

const old = [q("¿Cómo va SAP?"), a("Sube.", "m1")];
const asked = (over: object) => ({
  question: "¿Cómo va SAP?",
  known: new Set(["m1"]),
  filed: 2,
  swap: [] as Turn[],
  again: false,
  ...over,
});

describe("a run that ended with no answer", () => {
  it("gives a regenerate its old answer back", () => {
    const shown = [q("antes"), a("ok"), q("¿Cómo va SAP?"), a("", undefined, "x")];
    expect(unswapped(shown, asked({ swap: old, again: true }))).toEqual([
      ...shown.slice(0, 2),
      ...old,
    ]);
  });

  it("keeps an edit's new words under the old exchange", () => {
    const shown = [q("¿Y Siemens?"), a("", undefined, "x")];
    expect(unswapped(shown, asked({ swap: old }))).toEqual([...old, ...shown]);
  });

  it("leaves a plain question as it is", () => {
    const shown = [...old, q("¿Y Siemens?"), a("", undefined, "x")];
    expect(unswapped(shown, asked({}))).toBe(shown);
  });
});

describe("what the server holds after a cut", () => {
  it("is the answer when it is new and to this question", () => {
    expect(
      answers([...old, q("¿Y hoy?"), a("Baja.", "m2")], asked({ question: "¿Y hoy?" })),
    ).toBe(true);
  });

  it("is not when the question never got there", () => {
    expect(answers(old, asked({ question: "¿Y hoy?" }))).toBe(false);
    expect(answers([], asked({}))).toBe(false);
  });

  it("tells an answer with no id by the turns there were", () => {
    const bare = [q("sí"), a("Hecho.")];
    const again = asked({ question: "sí", known: new Set() });
    expect(answers(bare, again)).toBe(false);
    expect(answers([...bare, ...bare], again)).toBe(true);
    const same = asked({ question: "sí", known: new Set(), swap: bare });
    expect(answers(bare, same)).toBe(false);
  });

  it("is not the old answer to the same words", () => {
    expect(answers(old, asked({}))).toBe(false);
  });
});
