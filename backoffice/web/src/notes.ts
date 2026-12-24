/** Where each message stands, and the list's filter. Pure, for the tests. */

import type { Note, NoteStatus, User } from "./api.ts";

export const STATUSES: { id: NoteStatus; label: string }[] = [
  { id: "pending", label: "Pendiente" },
  { id: "doing", label: "En proceso" },
  { id: "done", label: "Resuelto" },
];

/** `open` is pending and in progress together. */
export type Shown = NoteStatus | "open" | "all";

export const SHOWN: { id: Shown; label: string }[] = [
  { id: "open", label: "Abiertos" },
  ...STATUSES,
  { id: "all", label: "Todos" },
];

/** A rating without words has no status: only `all` lists it. */
export function shows(note: Note, shown: Shown): boolean {
  if (shown === "all") return true;
  if (!note.status) return false;
  return shown === "open" ? note.status !== "done" : note.status === shown;
}

export const openNotes = (users: User[]): number =>
  users.reduce((n, u) => n + u.feedback.filter((f) => shows(f, "open")).length, 0);

export function marked(users: User[], id: string, status: NoteStatus): User[] {
  return users.map((user) =>
    user.feedback.some((note) => note.id === id)
      ? {
          ...user,
          feedback: user.feedback.map((note) =>
            note.id === id ? { ...note, status } : note,
          ),
        }
      : user,
  );
}
