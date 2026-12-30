/** What a press on the number pad does to the text of its field. */

import { numeric } from "../shell/numbers";

export type PadKey = "delete" | "mark" | `${number}`;

/**
 * The field's text and caret after `key`, or null when the press changes
 * nothing: a second decimal mark, a delete with nothing before the caret.
 *
 * A mark typed first is "0,", and a digit replaces a lone leading zero: "0"
 * then "1" is 1, not 01.
 */
export function press(
  text: string,
  start: number,
  end: number,
  key: PadKey,
  mark: string,
): { text: string; at: number } | null {
  const after = text.slice(end);
  if (key === "delete") {
    const from = start === end ? Math.max(0, start - 1) : start;
    if (from === end) return null;
    return { text: text.slice(0, from) + after, at: from };
  }
  let before = text.slice(0, start);
  if (key === "mark") before += before === "" ? `0${mark}` : mark;
  else before = (before === "0" ? "" : before) + key;
  const next = before + after;
  // The pad has no minus, but a figure that came with one can be edited.
  return numeric(next.replace(/^-/, "")) ? { text: next, at: before.length } : null;
}
