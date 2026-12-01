/**
 * Words a page wrote for the assistant's field (`fillAssistant`), kept until
 * the composer takes them. In this tab's `sessionStorage`, so a composer that
 * mounts later still finds them; it takes them once and puts them in the field.
 *
 * Put in the field, never sent: the answer spends the account's daily
 * allowance, and that is the reader's press to make.
 */

const KEY = "chatDraft";

export function keepDraft(text: string, storage?: Storage | null): void {
  try {
    (storage ?? window.sessionStorage).setItem(KEY, text);
  } catch {
    // Private mode or storage off: the question is lost on the round trip,
    // which costs a retype and nothing else.
  }
}

/** The kept question, once: reading it clears it. */
export function takeDraft(storage?: Storage | null): string | null {
  try {
    const store = storage ?? window.sessionStorage;
    const text = store.getItem(KEY);
    if (text !== null) store.removeItem(KEY);
    return text || null;
  } catch {
    return null;
  }
}

/** Whether a question is waiting, without taking it. */
export function hasDraft(storage?: Storage | null): boolean {
  try {
    return Boolean((storage ?? window.sessionStorage).getItem(KEY));
  } catch {
    return false;
  }
}
