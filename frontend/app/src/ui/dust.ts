/**
 * Rounding dust, read as the server reads it (`stocks.portfolio.dust`).
 *
 * A broker that sells fractional shares prints rounded quantities: bought
 * 1.23456789, sold "all" as 1.2345, and ten cents stay open; or a sale a hair
 * larger than what is held. Such a gap is dust when it is worth less than one
 * unit of the trade currency at the sale's price AND is at most 2% of what was
 * held. Both: the value alone would close a deliberate 0.50 buy, the share
 * alone would close 2% of a large position. Keep the two in step with the
 * Python constants.
 */
const MAX_VALUE = 1;
const MAX_SHARE = 0.02;

const MINOR = new Set(["GBX", "ZAC", "ILA"]);

/** Whether `gap` shares are rounding next to `held`, at `price` a share. */
export function isDust(
  gap: number,
  held: number,
  price: number,
  currency = "",
): boolean {
  if (!(gap > 1e-9) || !(held > 1e-9) || !(price > 0)) return false;
  const value = (gap * price) / (MINOR.has(currency.toUpperCase()) ? 100 : 1);
  return value < MAX_VALUE && gap <= MAX_SHARE * held;
}

/** Whether a sale of `quantity` out of `held` sells everything, rounding apart. */
export function soldAll(
  quantity: number,
  held: number,
  price: number,
  currency = "",
): boolean {
  return (
    quantity > 0 &&
    held > 1e-9 &&
    (Math.abs(quantity - held) <= 1e-9 ||
      isDust(Math.abs(quantity - held), held, price, currency))
  );
}
