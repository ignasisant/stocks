/**
 * A sentence that names ETFs ("HYG/LQD, 20 sessions") with each name drawn as
 * a ticker: logo and link, as everywhere else in the app.
 *
 * Only the proxies the composite itself is built from are matched. A generic
 * "any capitals" rule would turn VIX, FRED and HY into tickers.
 */

import { Fragment } from "react";

import { TickerCell } from "../../shell/tickers";

const PROXIES = /\b(SPY|RSP|TLT|HYG|LQD|EEM|IEF)\b/;

export function TickerText({ text }: { text: string }) {
  return (
    <>
      {text.split(PROXIES).map((part, i) =>
        // split() with a capture group puts the matches at the odd slots.
        i % 2 === 1 ? (
          <TickerCell key={i} ticker={part} name={false} />
        ) : (
          <Fragment key={i}>{part}</Fragment>
        ),
      )}
    </>
  );
}
