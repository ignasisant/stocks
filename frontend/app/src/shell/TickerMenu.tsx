/**
 * What a held ticker offers (`tickerHold`): the four things its page is most
 * often opened for, one press away. Each lands where it is done, so nothing is
 * edited here but the star.
 */

import { useEffect, useState } from "react";

import { SidePanel } from "../ui/SidePanel";
import { toast } from "../ui/toast";
import { get, send } from "./api";
import { fillAssistant } from "./assistant";
import { forgetSearches } from "./findTickers";
import { Icon } from "./Icon";
import { useT } from "./i18n";
import { BASE, navigate } from "./router";
import { TickerCell } from "./tickers";
import { type Wanted, wantOnTicker } from "./tickerHold";
import "./tickerMenu.css";

export default function TickerMenu({
  ticker,
  onClose,
}: {
  ticker: string;
  onClose: () => void;
}) {
  const t = useT();
  // null until the list answers: which way the star goes is not known before.
  const [starred, setStarred] = useState<boolean | null>(null);
  useEffect(() => {
    let live = true;
    get<{ entries?: { ticker: string; favorite?: boolean }[] }>("/watchlist")
      .then((body) => {
        const entry = body.entries?.find((one) => one.ticker === ticker);
        if (live) setStarred(!!entry?.favorite);
      })
      .catch(() => undefined);
    return () => {
      live = false;
    };
  }, [ticker]);

  const open = (what: Wanted) => {
    wantOnTicker(ticker, what);
    onClose();
    navigate(`${BASE}/ticker?${new URLSearchParams({ ticker })}`);
  };
  const star = () => {
    onClose();
    const favorite = !starred;
    forgetSearches();
    send("POST", "/watchlist", { ticker, favorite }).then(
      () =>
        toast.ok(
          t(favorite ? "widgets.toast_fav_added" : "widgets.toast_fav_removed", {
            ticker,
          }),
        ),
      () => toast.bad(t("common.failed")),
    );
  };

  return (
    <SidePanel
      className="ag-hold"
      label={t("nav.hold_title", { ticker })}
      menu
      // Its page, for the reader who held when they meant to press.
      head={
        <span onClick={onClose}>
          <TickerCell ticker={ticker} />
        </span>
      }
      onClose={onClose}
    >
      <div className="ag-hold-list">
        {/* An index, a currency pair or a future is read, never held. */}
        {/^\^|=[XF]$/.test(ticker) ? null : (
          <button type="button" className="ag-hold-item" onClick={() => open("trade")}>
            <Icon name="add" />
            {t("ticker.trade_title")}
          </button>
        )}
        <button type="button" className="ag-hold-item" onClick={() => open("alerts")}>
          <Icon name="notifications" />
          {t("nav.hold_alert")}
        </button>
        <button
          type="button"
          className="ag-hold-item"
          disabled={starred === null}
          onClick={star}
        >
          <Icon name="star" />
          {t(starred ? "widgets.remove_favorite" : "widgets.add_favorite")}
        </button>
        <button
          type="button"
          className="ag-hold-item"
          onClick={() => {
            onClose();
            fillAssistant(t("nav.hold_ask_stem", { ticker }));
          }}
        >
          <Icon name="chat_bubble" />
          {t("nav.hold_ask")}
        </button>
      </div>
    </SidePanel>
  );
}
