import { describe, expect, it } from "vitest";

import type { Note, User } from "./api.ts";
import { marked, openNotes, shows } from "./notes.ts";

const note = (id: string, status?: Note["status"]): Note => ({
  ts: "2026-12-17T10:00:00Z",
  kind: "idea",
  text: "t",
  stars: null,
  page: "",
  id,
  status,
});
const users = [
  { id: "ana", feedback: [note("a", "pending"), note("b", "done")] },
  { id: "leo", feedback: [note("c", "doing"), note("d", null)] },
] as unknown as User[];

describe("notes", () => {
  it("open is pending and in progress; a wordless rating is only in all", () => {
    const all = users.flatMap((u) => u.feedback);
    const ids = (s: Parameters<typeof shows>[1]) =>
      all.filter((n) => shows(n, s)).map((n) => n.id);
    expect(ids("open")).toEqual(["a", "c"]);
    expect(ids("done")).toEqual(["b"]);
    expect(ids("all")).toEqual(["a", "b", "c", "d"]);
    expect(openNotes(users)).toBe(2);
  });

  it("marks one message and leaves the other accounts as they were", () => {
    const next = marked(users, "a", "done");
    expect(openNotes(next)).toBe(1);
    expect(next[1]).toBe(users[1]);
  });
});
