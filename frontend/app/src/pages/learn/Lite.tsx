/**
 * Home for somebody who does not invest yet: the lessons first, and what there
 * is to try without money. Everything else in the app is about positions they
 * do not have; the way to bring some in stays above every page (`BringBar`).
 */

import "./learn.css";
import { get } from "../../shell/api";
import { openAssistant } from "../../shell/assistant";
import { Icon } from "../../shell/Icon";
import { useLang, useT } from "../../shell/i18n";
import { Loaded, Skeleton } from "../../shell/Layout";
import { Link } from "../../shell/router";
import { useApi } from "../../shell/useApi";
import Paths from "./Paths";
import type { Curriculum } from "./types";
import { useProgress } from "./useProgress";

export default function Lite() {
  const t = useT();
  const lang = useLang();
  const curriculum = useApi(() => get<Curriculum>("/learn", { lang }), [lang]);
  const progress = useProgress(
    curriculum.state === "loaded" ? curriculum.data.done : null,
  );
  const inside = (icon: string, title: string, sub: string) => (
    <>
      <Icon name={icon} size={20} />
      <span>
        <b>{title}</b>
        <small>{sub}</small>
      </span>
    </>
  );
  return (
    <>
      <h1 className="lr-page-title">{t("learn.lite_title")}</h1>
      <p className="lr-lead">{t("learn.lite_lead")}</p>
      <Loaded query={curriculum} skeleton={<Skeleton rows={8} />}>
        {(data) => <Paths curriculum={data} done={progress.done ?? new Set()} />}
      </Loaded>
      <section aria-labelledby="lr-try" className="lr-try">
        <h2 id="lr-try">{t("learn.lite_try")}</h2>
        <div className="lr-try-rows">
          <Link className="lr-try-row" page="watchlist">
            {inside("visibility", t("learn.lite_watch"), t("learn.lite_watch_sub"))}
          </Link>
          <Link className="lr-try-row" page="ticker">
            {inside("query_stats", t("learn.lite_ticker"), t("learn.lite_ticker_sub"))}
          </Link>
          <button className="lr-try-row" onClick={openAssistant} type="button">
            {inside("chat_bubble", t("learn.lite_ask"), t("learn.lite_ask_sub"))}
          </button>
        </div>
      </section>
    </>
  );
}
