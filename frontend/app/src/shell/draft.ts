/**
 * Text the reader has typed but not yet saved, kept for this tab.
 *
 * A reload used to throw away whatever sat in a notes box or the onboarding
 * dialog until its save ran, and the save only ran on blur or a button press.
 * So a draft is written on every change and read back on mount; it is dropped
 * once the text is stored, or once the reader leaves the screen on purpose.
 * `sessionStorage`: one tab, survives a reload, gone with the tab.
 */

type Store = Pick<Storage, "getItem" | "setItem" | "removeItem">;

const PREFIX = "ag-draft:";

function session(): Store | null {
  try {
    return window.sessionStorage;
  } catch {
    return null;
  }
}

/** The draft kept under `key`, or null when there is none or it cannot be read. */
export function readDraft<T>(key: string, store: Store | null = session()): T | null {
  try {
    const raw = store?.getItem(PREFIX + key);
    return raw ? (JSON.parse(raw) as T) : null;
  } catch {
    return null;
  }
}

/** Keep `value` as the draft under `key`. A blocked store means no draft: the reload loses it, as before. */
export function writeDraft(
  key: string,
  value: unknown,
  store: Store | null = session(),
): void {
  try {
    store?.setItem(PREFIX + key, JSON.stringify(value));
  } catch {
    // Storage full or blocked: nothing to keep.
  }
}

/** Forget the draft under `key`. */
export function dropDraft(key: string, store: Store | null = session()): void {
  try {
    store?.removeItem(PREFIX + key);
  } catch {
    // Nothing kept, nothing to forget.
  }
}
