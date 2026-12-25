/**
 * Shared portfolios, one row a person: what they let this account read and
 * what this account lets them read, side by side.
 *
 * The two directions are two separate grants (`/sharing/with-me` and
 * `/sharing/grants`) and stay separate here: changing or stopping one never
 * touches the other. The list is drawn from those two cheap calls; the figures
 * of a book that is already open to the reader (how many positions, its
 * return) arrive afterwards, each from the same cut view the book page reads
 * (`/sharing/view/<id>`), so a row shows nothing the grant does not send.
 *
 * Inviting by address and one-use links stay in Settings; this page links there.
 */

import { useState } from "react";
import type { Facets, Grant, Offer, SharedBook } from "../../api.gen";
import { get, send } from "../../shell/api";
import { Loaded } from "../../shell/Layout";
import { useLang, useT } from "../../shell/i18n";
import { percent } from "../../shell/format";
import { Link, navigate } from "../../shell/router";
import { useApi as useQuery } from "../../shell/useApi";
import { Badge } from "../../ui/Badge";
import { Failure, Select } from "../../ui/Settings";
import { toneOf } from "../../ui/Kpi";
import {
  ALL,
  PERCENT,
  type Person,
  type Preset,
  cutKey,
  errorKey,
  hueOf,
  peopleOf,
  presetOf,
  shortDate,
} from "../../shell/circle";
import { Icon } from "../../shell/Icon";

const FILTERS = ["all", "inn", "out"] as const;
type Filter = (typeof FILTERS)[number];

/** Where a portfolio is shared from: the card in Settings. */
const SHARE_HREF = "/profile?tab=prefs#compartir";

type Lists = { grants: Grant[]; offers: Offer[] };

export function People() {
  const t = useT();
  // One list failing must not blank the other: the owner's side is read as
  // empty when it cannot be had, and the page still shows what is shared here.
  const query = useQuery(async (): Promise<Lists> => {
    const [offers, grants] = await Promise.all([
      get<Offer[]>("/sharing/with-me"),
      get<Grant[]>("/sharing/grants").catch(() => [] as Grant[]),
    ]);
    return { grants, offers };
  }, []);
  return (
    <>
      <h1 className="sh-title">{t("circle.people_title")}</h1>
      <p className="sh-lead">{t("circle.page_sub")}</p>
      <Loaded query={query}>
        {(lists, reload) => <List lists={lists} reload={reload} />}
      </Loaded>
    </>
  );
}

function ShareLink({ primary }: { primary?: boolean }) {
  const t = useT();
  return (
    <a
      className={primary ? "pr-btn pr-btn-p" : "pr-btn"}
      href={SHARE_HREF}
      onClick={(event) => {
        if (event.metaKey || event.ctrlKey || event.shiftKey || event.button !== 0)
          return;
        event.preventDefault();
        navigate(SHARE_HREF);
      }}
    >
      {t("circle.invite_someone")}
    </a>
  );
}

function List({ lists, reload }: { lists: Lists; reload: () => void }) {
  const t = useT();
  const [filter, setFilter] = useState<Filter>("all");
  const [asking, setAsking] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [failure, setFailure] = useState<string | null>(null);

  const run = (key: string, call: () => Promise<unknown>) => {
    setBusy(key);
    setFailure(null);
    call().then(
      () => {
        setBusy(null);
        setAsking(null);
        reload();
      },
      (error: unknown) => {
        setBusy(null);
        setFailure(t(errorKey(error)));
      },
    );
  };

  const people = peopleOf(lists.grants, lists.offers);
  if (people.length === 0)
    return (
      <section className="sh-card sh-emptycard">
        <h2>{t("circle.empty_title")}</h2>
        <p className="sh-lead">{t("circle.empty")}</p>
        <span className="sh-acts">
          <ShareLink primary />
        </span>
      </section>
    );

  const counts: Record<Filter, number> = {
    all: people.length,
    inn: people.filter((p) => p.inn).length,
    out: people.filter((p) => p.out).length,
  };
  const shown = people.filter((p) => filter === "all" || p[filter] !== null);

  return (
    <>
      <div className="sh-tools">
        <div className="sh-seg" role="group" aria-label={t("circle.filter")}>
          {FILTERS.map((f) => (
            <button
              key={f}
              type="button"
              aria-pressed={filter === f}
              onClick={() => setFilter(f)}
            >
              {t(`circle.filter_${f}`)} <span>{counts[f]}</span>
            </button>
          ))}
        </div>
        <ShareLink primary />
      </div>
      <section className="sh-card" aria-label={t("circle.people_title")}>
        {shown.length === 0 ? (
          <p className="sh-note">{t("circle.none_here")}</p>
        ) : (
          <ul className="sh-people">
            {shown.map((p) => (
              <li key={p.email} className="sh-person">
                <div className="sh-face">
                  <span
                    className="sh-avatar"
                    style={{ "--sh-hue": hueOf(p.email) } as React.CSSProperties}
                    aria-hidden="true"
                  >
                    {p.email.charAt(0).toUpperCase()}
                  </span>
                  <b>{p.email}</b>
                  {p.inn?.status === "pending" || p.out?.status === "pending" ? (
                    <Badge>{t("circle.status_pending")}</Badge>
                  ) : p.inn && p.out ? (
                    <Badge tone="brand">{t("circle.tag_mutual")}</Badge>
                  ) : null}
                </div>
                <div className="sh-dirs">
                  <Incoming person={p} busy={busy !== null} run={run} />
                  <Outgoing
                    person={p}
                    busy={busy !== null}
                    asking={asking === p.email}
                    ask={(on) => setAsking(on ? p.email : null)}
                    run={run}
                  />
                </div>
              </li>
            ))}
          </ul>
        )}
      </section>
      <Failure message={failure} />
    </>
  );
}

type Run = (key: string, call: () => Promise<unknown>) => void;

function Label({ way }: { way: "inn" | "out" }) {
  const t = useT();
  return (
    <span className="sh-way">
      <Icon name={way === "inn" ? "arrow_back" : "arrow_forward"} size={14} />
      {t(`circle.dir_${way}`)}
    </span>
  );
}

/** What this person lets the reader see. */
function Incoming({ person, busy, run }: { person: Person; busy: boolean; run: Run }) {
  const t = useT();
  const lang = useLang();
  const offer = person.inn;
  if (!offer)
    return (
      <div className="sh-dir sh-dir-off">
        <span className="sh-txt">
          <Label way="inn" />
          <span className="sh-val">{t("circle.nothing")}</span>
          <span className="sh-meta">{t("circle.in_none")}</span>
        </span>
      </div>
    );
  const path = `/sharing/with-me/${encodeURIComponent(offer.id)}`;
  const leave = () => run(offer.id, () => send("DELETE", path));
  if (offer.status === "pending")
    return (
      <div className="sh-dir">
        <span className="sh-txt">
          <Label way="inn" />
          <span className="sh-val">{t("circle.in_invites")}</span>
          <span className="sh-meta">{t(cutKey(offer.facets, offer.preset))}</span>
        </span>
        <span className="sh-acts">
          <button
            type="button"
            className="pr-btn pr-btn-p"
            disabled={busy}
            onClick={() => run(offer.id, () => send<Offer>("POST", `${path}/accept`))}
          >
            {t("circle.accept")}
          </button>
          <button type="button" className="pr-btn" disabled={busy} onClick={leave}>
            {t("circle.decline")}
          </button>
        </span>
      </div>
    );
  const countOnly = offer.facets.composition === "count";
  const since = t("circle.since", {
    date: shortDate(offer.accepted ?? offer.created, lang),
  });
  return (
    <div className="sh-dir">
      <span className="sh-txt">
        <Label way="inn" />
        <Figures offer={offer} since={since} />
      </span>
      <span className="sh-acts">
        {!countOnly && (
          <Link
            page="shared"
            params={{ grant: offer.id }}
            className="pr-btn"
            label={t("circle.open_of", { owner: person.email })}
          >
            {t("circle.open")}
          </Link>
        )}
        <button
          type="button"
          className="pr-btn sh-quiet"
          disabled={busy}
          aria-label={t("circle.leave_of", { owner: person.email })}
          onClick={leave}
        >
          {t("circle.leave")}
        </button>
      </span>
    </div>
  );
}

/**
 * The headline and the line under it for a book already open to the reader.
 * The cut is known at once; how many positions and the return come from the
 * book's own view, and a book that cannot be read just keeps the cut.
 */
function Figures({ offer, since }: { offer: Offer; since: string }) {
  const t = useT();
  const lang = useLang();
  const book = useQuery(
    () => get<SharedBook>(`/sharing/view/${encodeURIComponent(offer.id)}`),
    [offer.id],
  );
  const data = book.state === "loaded" ? book.data : null;
  const countOnly = offer.facets.composition === "count";
  const count = data ? t("circle.positions", { n: data.count }) : null;
  const twr = data?.performance?.twr_cumulative;
  const head = countOnly
    ? (count ?? t("circle.cut_count"))
    : t(cutKey(offer.facets, offer.preset));
  return (
    <>
      <span className="sh-val">{head}</span>
      <span className="sh-meta">
        {countOnly ? (
          <>{t("circle.in_count_only")} · </>
        ) : (
          <>
            {book.state === "loading" && (
              <span className="sh-wait" aria-hidden="true" />
            )}
            {count && <>{count} · </>}
            {twr != null && (
              <>
                <span className={`tone-${toneOf(twr)}`}>
                  {percent(twr, { lang, tight: true, signed: true })}
                </span>{" "}
                {t("circle.twr_short")} ·{" "}
              </>
            )}
          </>
        )}
        {since}
      </span>
    </>
  );
}

/** What the reader lets this person see. */
function Outgoing({
  person,
  busy,
  asking,
  ask,
  run,
}: {
  person: Person;
  busy: boolean;
  asking: boolean;
  ask: (on: boolean) => void;
  run: Run;
}) {
  const t = useT();
  const grant = person.out;
  if (!grant)
    return (
      <div className="sh-dir sh-dir-off">
        <span className="sh-txt">
          <Label way="out" />
          <span className="sh-val">{t("circle.nothing")}</span>
          <span className="sh-meta">{t("circle.out_none")}</span>
        </span>
        <span className="sh-acts">
          <button
            type="button"
            className="pr-btn"
            disabled={busy}
            onClick={() =>
              run(`new:${person.email}`, () =>
                send<Grant>("POST", "/sharing/grants", {
                  email: person.email,
                  preset: "percent",
                }),
              )
            }
          >
            {t("circle.share_mine")}
          </button>
        </span>
      </div>
    );
  const path = `/sharing/grants/${encodeURIComponent(grant.id)}`;
  const pending = grant.status === "pending";
  const stopWord = t(pending ? "circle.stop_pending" : "circle.stop");
  if (asking)
    return (
      <div className="sh-dir" role="group" aria-label={stopWord}>
        <span className="sh-txt sh-ask">
          {pending
            ? t("circle.confirm_other", { action: stopWord })
            : t("circle.confirm_stop", { who: person.email })}
        </span>
        <span className="sh-acts">
          <button
            type="button"
            className="pr-btn pr-btn-danger"
            disabled={busy}
            onClick={() => run(grant.id, () => send("DELETE", path))}
          >
            {stopWord}
          </button>
          <button type="button" className="pr-btn" onClick={() => ask(false)}>
            {t("circle.no")}
          </button>
        </span>
      </div>
    );
  // A hand-made cut is edited in Settings, where its three pieces are; here it
  // can only be kept or swapped for a preset.
  const preset = presetOf(grant.preset);
  const options: readonly Preset[] =
    preset === "custom" ? ["percent", "all", "custom"] : ["percent", "all"];
  const change = (next: Preset) => {
    if (next === preset) return;
    const facets: Facets =
      next === "all" ? ALL : next === "percent" ? PERCENT : grant.facets;
    run(grant.id, () =>
      send<Grant>("PATCH", path, {
        preset: next,
        facets: next === "custom" ? facets : undefined,
      }),
    );
  };
  return (
    <div className="sh-dir">
      <span className="sh-txt">
        <Label way="out" />
        <span className="sh-val">
          {pending ? t("circle.out_pending") : t(cutKey(grant.facets, grant.preset))}
        </span>
        <span className="sh-meta">
          {pending
            ? `${t("circle.sub_pending")} · ${t(cutKey(grant.facets, grant.preset))}`
            : t("circle.out_live")}
        </span>
      </span>
      <span className="sh-acts">
        <Select
          value={preset}
          options={options}
          labelOf={(p) => t(`circle.preset_${p}`)}
          label={t("circle.sees_of", { who: person.email })}
          disabled={busy}
          onPick={change}
        />
        <button
          type="button"
          className="pr-btn sh-quiet"
          disabled={busy}
          onClick={() => ask(true)}
        >
          {stopWord}
        </button>
      </span>
    </div>
  );
}
