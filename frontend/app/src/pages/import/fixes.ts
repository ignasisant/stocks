/**
 * The reader's word on a ticker, laid over the preview.
 *
 * A statement the model read carries the names the model gave, and one of
 * them can be another company (`Preview.doubted`, or a reader who simply sees
 * it). The reader confirms the ticker or picks the line it really was, the
 * server checks that line against the fills (`POST /import/ticker`), and the
 * rows are renamed here: the preview is not asked again, because the same bytes
 * would be read to the same name. A commit sends the rows back, so the rows it
 * sends are these.
 */

import type { Preview, Row } from "./api";

/** `symbol` is the line the code's rows become; the code itself when the
 *  reader said the ticker was right as read. */
export type Fix = { code: string; currency: string; symbol: string };

const DOUBT = "validate.ticker_doubt";
// A code nobody recognised that the reader has now named is recognised.
const UNKNOWN = "validate.unknown_ticker";

/** Whether the row's ticker is one the prices do not back. */
export const inDoubt = (row: Row): boolean =>
  row.issues.some((issue) => issue.key === DOUBT);

const without = (row: Row, keys: string[]): Row["issues"] =>
  row.issues.filter((issue) => !keys.includes(issue.key));

function fixed(row: Row, fix: Fix): Row {
  if (row.ticker !== fix.code || row.currency !== fix.currency) return row;
  if (fix.symbol === fix.code) return { ...row, issues: without(row, [DOUBT]) };
  return {
    ...row,
    ticker: fix.symbol,
    issues: without(row, [DOUBT, UNKNOWN]),
    // Measured against the other company's quote.
    gain: null,
  };
}

/** The preview with one name put right: what is shown and what is sent. */
export function corrected(preview: Preview, fix: Fix): Preview {
  const importable = preview.importable.map((row) => fixed(row, fix));
  const held = new Set(importable.map((row) => row.ticker));
  const doubted = new Set(importable.filter(inDoubt).map((row) => row.ticker));
  return {
    ...preview,
    importable,
    // A sale refused under the wrong name is that name's sale too.
    rejected: preview.rejected.map((row) => fixed(row, fix)),
    unlisted: preview.unlisted?.filter((code) => held.has(code)),
    doubted: preview.doubted?.filter((code) => doubted.has(code)),
  };
}
