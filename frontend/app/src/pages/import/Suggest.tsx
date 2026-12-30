/**
 * What a code could be, offered before the reader has to say it.
 *
 * The statement's own words (the code, the name beside it) find the companies,
 * and only one whose closes fit the fills is offered (`POST /import/venues` with
 * no query). One press takes it. Typing a name (`Lines`) is the way out when none
 * is right, and the first thing shown when there is nothing to offer.
 */

import { useContext, useState } from "react";
import type { ReactNode } from "react";
import { calendarDay } from "../../shell/dates";
import { useT } from "../../shell/i18n";
import { useQuietBanner } from "../../shell/Loading";
import { useApi } from "../../shell/useApi";
import { Status } from "../../ui/Status";
import { venueOptions } from "./api";
import { Mark, Printed } from "./Company";
import { once } from "./lines";
import type { Traded } from "./lines";
import { useVocabulary } from "./text";
import { Lines, usePick } from "./Venues";
import type { Picking } from "./Venues";

export type Sure = "high" | "possible";

/** One company offered: its mark, its name, where it trades, how sure. */
export function Offer({
  symbol,
  name,
  sub,
  sure,
  disabled = false,
  onPick,
}: {
  symbol: string;
  name: string;
  sub: string[];
  sure: Sure;
  disabled?: boolean;
  onPick: () => void;
}) {
  const t = useT();
  return (
    <button className="ims-row" disabled={disabled} onClick={onPick} type="button">
      <Mark ticker={symbol} />
      <span className="ims-row-text">
        <span className="ims-row-title">{name || symbol}</span>
        <span className="ims-row-sub">
          {[symbol, ...sub].filter(Boolean).join(" · ")}
        </span>
      </span>
      <span className={`ims-sure ims-sure-${sure}`}>{t(`import.sure_${sure}`)}</span>
    </button>
  );
}

export function Suggest({
  code,
  traded,
  skip,
  children,
  ...picking
}: Picking & {
  code: string;
  traded: Traded;
  /** A line not to offer: the ticker the rows already carry. */
  skip?: string;
  /** What else the reader can answer, beside "search by name". */
  children?: ReactNode;
}) {
  const t = useT();
  const vocab = useVocabulary();
  const printed = useContext(Printed)[code] ?? "";
  const [typing, setTyping] = useState(false);
  const { currency, fills } = traded;
  const [ask] = useState(() =>
    once(() => venueOptions(code, currency, fills, "", printed)),
  );
  const found = useApi(ask, [ask]);
  const { busy, said, use } = usePick(picking);
  // Each code says its own wait here, and the banner would sit on an offer.
  useQuietBanner(true);

  const answer = found.state === "loaded" ? found.data : null;
  const offers = (answer?.options ?? []).filter(
    (option) => option.agrees === true && option.symbol !== skip,
  );
  const nothing = found.state === "failed" || (answer !== null && offers.length === 0);

  return (
    <div className="im-venue-body">
      {!answer && !nothing && (
        <div className="ims-rows ims-rows-wait">
          <Status label={t("import.work_suggest")} />
        </div>
      )}
      {offers.length > 0 && (
        <div className="ims-rows">
          {offers.map((option) => (
            <Offer
              disabled={busy !== null}
              key={option.symbol}
              name={option.name}
              onPick={() => void use(option.symbol, "suggested")}
              sub={[
                option.exchange,
                option.close === null
                  ? ""
                  : t("import.suggest_closed", {
                      price: vocab.price(option.close, currency),
                      day: calendarDay(answer!.day),
                    }),
              ]}
              sure={option.confidence ?? "possible"}
              symbol={option.symbol}
            />
          ))}
        </div>
      )}
      {said}
      {nothing && (
        <p className="im-fine">
          {t(
            found.state === "failed" || answer?.throttled
              ? "import.venue_retry"
              : "import.suggest_none",
          )}
        </p>
      )}
      {(nothing || typing) && (
        <Lines code={code} skip={skip} traded={traded} {...picking} />
      )}
      <div className="ims-ways">
        {!nothing && !typing && (
          <button className="ims-quiet" onClick={() => setTyping(true)} type="button">
            {t("import.suggest_other")}
          </button>
        )}
        {children}
      </div>
    </div>
  );
}
