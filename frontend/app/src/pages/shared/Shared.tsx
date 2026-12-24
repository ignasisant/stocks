/**
 * Shared with me: the portfolios other people let this account read.
 *
 * Two views on one URL. Without a query it is the inbox — invitations to
 * accept or decline, and the portfolios already accepted. `?grant=<id>` opens
 * one of them, read only. What a book shows is decided on the server, by the
 * grant (`api/routes/circle.py`): this page draws whatever fields arrive and
 * never asks for more, so a field the owner kept back is simply not there.
 *
 * Full width, tickers as logo + link like everywhere, percentages tight, money
 * only where the grant sent it.
 */

import { useState } from "react";
import "./shared.css";
import type {
  Facets,
  LinkPreview,
  Offer,
  SharedBook,
  SharedPosition,
} from "../../api.gen";
import { ApiError, get, send } from "../../shell/api";
import { Loaded } from "../../shell/Layout";
import { useLang, useT } from "../../shell/i18n";
import { DASH, money, percent } from "../../shell/format";
import { Link, navigate, useRoute } from "../../shell/router";
import { TickerCell } from "../../shell/tickers";
import { useApi as useQuery } from "../../shell/useApi";
import { Failure } from "../../ui/Settings";
import { Kpi, KpiGrid, toneOf } from "../../ui/Kpi";
import {
  dropJoin,
  errorKey,
  pendingJoin,
  youSeeKey,
  shortDate,
  summaryKey,
} from "../../shell/circle";
import { Icon } from "../../shell/Icon";

export default function Page() {
  const { params } = useRoute();
  const grant = (params.get("grant") ?? "").trim();
  // Held here once read: the link is out of the address bar, and leaving the
  // card (accepted, declined, dead) is what lets the inbox show again.
  const [join, setJoin] = useState(pendingJoin);
  if (grant) return <BookView id={grant} />;
  if (!join) return <Inbox />;
  return (
    <Join
      token={join}
      done={() => {
        dropJoin();
        setJoin("");
      }}
    />
  );
}

// ------------------------------------------------------------- join a link

/** Someone's invitation link, opened. Looking at it takes nothing: the book
 * is theirs to read only once they press Accept, which spends the link. The
 * token travels in a body, never in a request URL. */
function Join({ token, done }: { token: string; done: () => void }) {
  const t = useT();
  const query = useQuery(
    () => send<LinkPreview>("POST", "/sharing/links/preview", { token }),
    [token],
  );
  const [busy, setBusy] = useState(false);
  const [failure, setFailure] = useState<string | null>(null);
  const gone =
    query.state === "failed" &&
    query.error instanceof ApiError &&
    query.error.status === 404;

  const accept = () => {
    setBusy(true);
    setFailure(null);
    send<Offer>("POST", "/sharing/links/redeem", { token }).then(
      (offer) => {
        done();
        navigate(`/shared?grant=${encodeURIComponent(offer.id)}`);
      },
      (error: unknown) => {
        setBusy(false);
        setFailure(
          error instanceof ApiError && error.status === 404
            ? t("circle.link_gone")
            : t(errorKey(error)),
        );
      },
    );
  };

  return (
    <>
      <h1 className="sh-title">{t("nav.shared")}</h1>
      {gone ? (
        <section className="sh-card sh-emptycard">
          <h2>{t("circle.dead_title")}</h2>
          <p className="sh-lead">{t("circle.dead_help")}</p>
          <button type="button" className="pr-btn" onClick={done}>
            {t("circle.dead_back")}
          </button>
        </section>
      ) : (
        <Loaded query={query}>
          {(offer) => (
            <section className="sh-card" aria-labelledby="sh-join">
              <h2 id="sh-join">{t("circle.join_title", { owner: offer.owner })}</h2>
              <p className="sh-lead">{t("circle.join_help")}</p>
              <span className="sh-sub">{t("circle.join_sees")}</span>
              <ul className="sh-see">
                {seeing(offer.facets).map(([ok, key]) => (
                  <li key={key} className={ok ? "ok" : "no"}>
                    <Icon name={ok ? "check" : "close"} size={16} />
                    <span>{t(key)}</span>
                  </li>
                ))}
              </ul>
              <span className="sh-acts">
                <button
                  type="button"
                  className="pr-btn pr-btn-p"
                  disabled={busy}
                  onClick={accept}
                >
                  {t("circle.accept")}
                </button>
                <button type="button" className="pr-btn" disabled={busy} onClick={done}>
                  {t("circle.decline")}
                </button>
              </span>
              <Failure message={failure} />
            </section>
          )}
        </Loaded>
      )}
    </>
  );
}

/** What an invitation lets its reader see, as the checklist the card draws:
 * [shown, copy key]. Read off the grant's facets, so it cannot promise more
 * or less than the server will send. */
function seeing(f: Facets): [boolean, string][] {
  const names = f.composition === "weights";
  return [
    [true, names ? "circle.see_names" : "circle.see_count"],
    ...(names ? ([[true, "circle.see_weights"]] as [boolean, string][]) : []),
    [f.performance, f.performance ? "circle.see_returns" : "circle.see_no_returns"],
    [f.amounts, f.amounts ? "circle.see_amounts" : "circle.see_no_amounts"],
  ];
}

// ------------------------------------------------------------------ inbox

function Inbox() {
  const t = useT();
  const query = useQuery(() => get<Offer[]>("/sharing/with-me"), []);
  return (
    <>
      <h1 className="sh-title">{t("nav.shared")}</h1>
      <p className="sh-lead">{t("circle.page_sub")}</p>
      <Loaded query={query}>
        {(offers, reload) => <Offers offers={offers} reload={reload} />}
      </Loaded>
    </>
  );
}

function Offers({ offers, reload }: { offers: Offer[]; reload: () => void }) {
  const t = useT();
  const lang = useLang();
  const [busy, setBusy] = useState<string | null>(null);
  const [failure, setFailure] = useState<string | null>(null);

  const act = (id: string, run: () => Promise<unknown>) => {
    setBusy(id);
    setFailure(null);
    run().then(
      () => {
        setBusy(null);
        reload();
      },
      (error: unknown) => {
        setBusy(null);
        setFailure(t(errorKey(error)));
      },
    );
  };
  const accept = (id: string) =>
    act(id, () =>
      send<Offer>("POST", `/sharing/with-me/${encodeURIComponent(id)}/accept`),
    );
  const leave = (id: string) =>
    act(id, () => send("DELETE", `/sharing/with-me/${encodeURIComponent(id)}`));

  const pending = offers.filter((o) => o.status === "pending");
  const accepted = offers.filter((o) => o.status === "accepted");
  if (offers.length === 0)
    return (
      <section className="sh-card sh-emptycard">
        <h2>{t("circle.empty_title")}</h2>
        <p className="sh-lead">{t("circle.empty")}</p>
      </section>
    );
  return (
    <div className="sh-lists">
      {pending.length > 0 && (
        <section className="sh-card" aria-labelledby="sh-pending">
          <h2 id="sh-pending">
            {t("circle.pending_title")}
            <span className="sh-count">{pending.length}</span>
          </h2>
          <ul className="sh-rows">
            {pending.map((o) => (
              <li key={o.id} className="sh-row">
                <span className="sh-who">
                  <b>{o.owner}</b>
                  <span className="sh-meta">
                    {t("circle.invites_you")} · {t(youSeeKey(o.facets, o.preset))}
                  </span>
                </span>
                <span className="sh-acts">
                  <button
                    type="button"
                    className="pr-btn pr-btn-p"
                    disabled={busy !== null}
                    onClick={() => accept(o.id)}
                  >
                    {t("circle.accept")}
                  </button>
                  <button
                    type="button"
                    className="pr-btn"
                    disabled={busy !== null}
                    onClick={() => leave(o.id)}
                  >
                    {t("circle.decline")}
                  </button>
                </span>
              </li>
            ))}
          </ul>
        </section>
      )}
      {accepted.length > 0 && (
        <section className="sh-card" aria-labelledby="sh-accepted">
          <h2 id="sh-accepted">
            {t("circle.accepted_title")}
            <span className="sh-count">{accepted.length}</span>
          </h2>
          <ul className="sh-rows">
            {accepted.map((o) => (
              <li key={o.id} className="sh-row">
                <span className="sh-who">
                  <b>{o.owner}</b>
                  <span className="sh-meta">
                    {t("circle.sub_accepted", {
                      date: shortDate(o.accepted ?? o.created, lang),
                      sees: t(youSeeKey(o.facets, o.preset)),
                    })}
                  </span>
                </span>
                <span className="sh-acts">
                  <Link
                    page="shared"
                    params={{ grant: o.id }}
                    className="pr-btn pr-btn-p"
                  >
                    {t("circle.open")}
                  </Link>
                  <button
                    type="button"
                    className="pr-btn"
                    disabled={busy !== null}
                    onClick={() => leave(o.id)}
                  >
                    {t("circle.leave")}
                  </button>
                </span>
              </li>
            ))}
          </ul>
        </section>
      )}
      <Failure message={failure} />
    </div>
  );
}

// ------------------------------------------------------------------- book

function BookView({ id }: { id: string }) {
  const t = useT();
  const query = useQuery(
    () => get<SharedBook>(`/sharing/view/${encodeURIComponent(id)}`),
    [id],
  );
  const gone =
    query.state === "failed" &&
    query.error instanceof ApiError &&
    query.error.status === 404;
  return (
    <>
      <Link page="shared" className="pr-btn sh-back">
        ← {t("circle.back")}
      </Link>
      {gone ? (
        <p className="sh-empty">{t("circle.gone")}</p>
      ) : (
        <Loaded query={query}>{(book) => <Book book={book} />}</Loaded>
      )}
    </>
  );
}

function Book({ book }: { book: SharedBook }) {
  const t = useT();
  const lang = useLang();
  const f: Facets = book.facets;
  const pct = (v: number | null | undefined, signed = false) =>
    percent(v, { lang, tight: true, signed }) ?? DASH;
  const cash = (v: number | null | undefined) =>
    money(v, { lang, currency: book.base }) ?? DASH;
  const perf = book.performance;
  const amounts = book.amounts;
  const withAmounts = book.positions.some((p) => p.amounts);

  return (
    <>
      <h1 className="sh-title">{t("circle.title_of", { owner: book.owner })}</h1>
      <p className="sh-lead">
        {t(summaryKey(f))} · {t("circle.positions", { n: book.count })}
      </p>
      <div className="sh-banner" role="note">
        <Icon name="lock" size={16} />
        <span>
          {t("circle.read_only", { owner: book.owner })} · {t(youSeeKey(f))}
        </span>
      </div>
      {(perf || amounts) && (
        <KpiGrid>
          {amounts && (
            <>
              <Kpi label={t("circle.kpi_value")} value={cash(amounts.value)} />
              {amounts.injected != null && (
                <Kpi label={t("circle.kpi_cost")} value={cash(amounts.injected)} />
              )}
              <Kpi
                label={t("circle.kpi_gain")}
                value={cash(amounts.pnl)}
                valueTone={toneOf(amounts.pnl)}
              />
            </>
          )}
          {perf && (
            <>
              <Kpi
                label={t("circle.kpi_twr")}
                value={pct(perf.twr_cumulative, true)}
                valueTone={toneOf(perf.twr_cumulative)}
              />
              <Kpi label={t("circle.kpi_irr")} value={pct(perf.irr, true)} />
              <Kpi
                label={t("circle.kpi_drawdown")}
                value={pct(perf.twr_max_drawdown)}
              />
            </>
          )}
          {!amounts && (
            <Kpi label={t("circle.kpi_positions")} value={String(book.count)} />
          )}
        </KpiGrid>
      )}
      {book.unpriced > 0 && (
        <p className="sh-note">{t("circle.unpriced", { n: book.unpriced })}</p>
      )}
      {book.positions.length > 0 && (
        <div
          className="sh-table"
          role="region"
          aria-label={t("circle.positions", { n: book.count })}
        >
          <table>
            <thead>
              <tr>
                <th scope="col">{t("circle.col_holding")}</th>
                <th scope="col" className="num">
                  {t("circle.col_weight")}
                </th>
                {f.performance && (
                  <>
                    <th scope="col" className="num">
                      {t("circle.col_total")}
                    </th>
                    <th scope="col" className="num">
                      {t("circle.col_day")}
                    </th>
                    <th scope="col" className="num">
                      {t("circle.col_week")}
                    </th>
                    <th scope="col" className="num">
                      {t("circle.col_month")}
                    </th>
                  </>
                )}
                {withAmounts && (
                  <>
                    <th scope="col" className="num">
                      {t("circle.col_cost")}
                    </th>
                    <th scope="col" className="num">
                      {t("circle.col_value")}
                    </th>
                    <th scope="col" className="num">
                      {t("circle.col_gain")}
                    </th>
                  </>
                )}
              </tr>
            </thead>
            <tbody>
              {book.positions.map((p) => (
                <Row
                  key={p.ticker}
                  p={p}
                  perf={f.performance}
                  amounts={withAmounts}
                  pct={pct}
                  cash={cash}
                />
              ))}
            </tbody>
          </table>
        </div>
      )}
      {!withAmounts && book.positions.length > 0 && (
        <p className="sh-note">{t("circle.no_amounts")}</p>
      )}
    </>
  );
}

function Row({
  p,
  perf,
  amounts,
  pct,
  cash,
}: {
  p: SharedPosition;
  perf: boolean;
  amounts: boolean;
  pct: (v: number | null | undefined, signed?: boolean) => string;
  cash: (v: number | null | undefined) => string;
}) {
  const tone = (v: number | null | undefined) => `tone-${toneOf(v)}`;
  return (
    <tr>
      <th scope="row">
        <TickerCell ticker={p.ticker} />
      </th>
      <td className="num">{pct(p.weight)}</td>
      {perf && (
        <>
          <td className={`num ${tone(p.pnl_pct)}`}>{pct(p.pnl_pct, true)}</td>
          <td className={`num ${tone(p.day_pct)}`}>{pct(p.day_pct, true)}</td>
          <td className={`num ${tone(p.week_pct)}`}>{pct(p.week_pct, true)}</td>
          <td className={`num ${tone(p.month_pct)}`}>{pct(p.month_pct, true)}</td>
        </>
      )}
      {amounts && (
        <>
          <td className="num">{cash(p.amounts?.cost)}</td>
          <td className="num">{cash(p.amounts?.value)}</td>
          <td className={`num ${tone(p.amounts?.pnl)}`}>{cash(p.amounts?.pnl)}</td>
        </>
      )}
    </tr>
  );
}
