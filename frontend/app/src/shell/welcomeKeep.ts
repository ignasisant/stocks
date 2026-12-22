/**
 * Where an unfinished first-run wizard was, so a reload brings it back on the
 * same screen with the answers already picked, rather than at "language"
 * with everything blank.
 *
 * The wizard is owed until it reaches its last screen (`Welcome`'s
 * `onFinished` stamps the account), so a reload mid-way opens it again; this
 * is what makes that a resume and not a restart. Kept in `sessionStorage`,
 * like a parked tour (`tourPark.ts`): one tab, survives a reload, gone with
 * the tab. Closed answers and the notes are kept; the pasted AI summary is not,
 * as it is long and the reader can paste it again.
 */

export type Kept = {
  at: string;
  /** Absent in a place kept before these were asked. */
  name?: string;
  birth?: string;
  source: string;
  uses: boolean | null;
  which: string;
  risk: string;
  horizon: string;
  knowledge: string;
  focus: string[];
  constraints: string[];
  notes: string;
};

const KEY = "ag-welcome";

type Store = Pick<Storage, "getItem" | "setItem" | "removeItem">;

function session(): Store | null {
  try {
    return window.sessionStorage;
  } catch {
    return null;
  }
}

const text = (v: unknown) => (typeof v === "string" ? v : "");
const list = (v: unknown) =>
  Array.isArray(v) ? v.filter((x): x is string => typeof x === "string") : [];

/** What was kept, or null when nothing was or it cannot be read. */
export function readKept(store: Store | null = session()): Kept | null {
  try {
    const raw = store?.getItem(KEY);
    if (!raw) return null;
    const v = JSON.parse(raw) as Record<string, unknown>;
    if (typeof v.at !== "string" || !v.at) return null;
    return {
      at: v.at,
      name: typeof v.name === "string" ? v.name : undefined,
      birth: typeof v.birth === "string" ? v.birth : undefined,
      source: text(v.source),
      uses: typeof v.uses === "boolean" ? v.uses : null,
      which: text(v.which),
      risk: text(v.risk),
      horizon: text(v.horizon),
      knowledge: text(v.knowledge),
      focus: list(v.focus),
      constraints: list(v.constraints),
      notes: text(v.notes),
    };
  } catch {
    return null;
  }
}

/** Keep the wizard's place; null forgets it (the wizard ended). */
export function writeKept(kept: Kept | null, store: Store | null = session()): void {
  try {
    if (kept) store?.setItem(KEY, JSON.stringify(kept));
    else store?.removeItem(KEY);
  } catch {
    // A private window or blocked storage: a reload restarts the wizard.
  }
}
