/** The text search over a list of tickers already on the page. */

/** Lower case, accents off: "energía" finds "Energia" and the other way round. */
const fold = (text: string) =>
  text
    .normalize("NFD")
    .replace(/[\u0300-\u036f]/g, "")
    .toLowerCase();

/**
 * The rows a table's search box keeps: those whose ticker, symbol or any of
 * `words` (name, sector, verdict — in the reader's language) holds the text.
 */
export function findRows<R extends { ticker: string; symbol: string }>(
  rows: R[],
  needle: string,
  words: (row: R) => (string | null | undefined)[],
): R[] {
  const want = fold(needle.trim());
  if (!want) return rows;
  return rows.filter((row) =>
    [row.ticker, row.symbol, ...words(row)].some(
      (text) => !!text && fold(text).includes(want),
    ),
  );
}
