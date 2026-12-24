import { useState, type ReactNode } from "react";

import type { Snapshot, User } from "./api.ts";
import { Bars } from "./Bars.tsx";
import { big } from "./format.ts";
import { Kpi } from "./Kpi.tsx";
import { Meters } from "./Meters.tsx";
import { metrics, people, plural } from "./metrics.ts";
import { SHOWN as FILTERS, shows, type Shown } from "./notes.ts";
import { NoteItem, RatingItem, type Mark } from "./Opinions.tsx";

const TOP = 10;
const SHOWN = 5;

/** The assistant: how much it is used, by whom, and what people said. */
export function Assistant({
  data,
  now,
  onOpen,
  onMark,
}: {
  data: Snapshot;
  now: number;
  onOpen: (id: string) => void;
  onMark: Mark;
}) {
  const [shown, setShown] = useState<Shown>("open");
  const m = metrics(data, now);
  const days = data.daily.map((d) => d.day);
  const real = people(data.users);
  const top = real
    .filter((u) => u.chats > 0)
    .sort((a, b) => b.chats - a.chats)
    .slice(0, TOP);
  const newest = (a: { ts: string }, b: { ts: string }) =>
    Date.parse(b.ts) - Date.parse(a.ts);
  const downs = real
    .flatMap((u) =>
      u.ratings.filter((r) => r.vote === "down").map((r) => ({ ...r, u })),
    )
    .sort(newest);
  const notes = real.flatMap((u) => u.feedback.map((n) => ({ ...n, u }))).sort(newest);
  // A snapshot from before the statuses has none: every message, no filter.
  const tracked = notes.some((n) => n.status);
  const listed = tracked ? notes.filter((n) => shows(n, shown)) : notes;
  const who = (u: User) => (
    <button
      type="button"
      className="bo-link"
      title={u.label}
      onClick={() => onOpen(u.id)}
    >
      {u.label}
    </button>
  );

  return (
    <>
      <dl className="bo-kpis">
        <Kpi {...m.chats} />
        <Kpi {...m.perActive} />
        <Kpi {...m.votes} />
        <Kpi {...m.notes} />
      </dl>
      <div className="bo-pair">
        <Bars
          title="Preguntas por día"
          days={days}
          values={data.daily.map((d) => d.chats)}
          color="var(--ag-series-3)"
          unit={(n) => plural(n, "pregunta", "preguntas")}
          total={`${m.chats.value} en total`}
          unknown={m.noLogs}
        />
        <Bars
          title="Tokens por día"
          days={days}
          values={data.daily.map((d) => d.tokens)}
          color="var(--ag-series-1)"
          unit={(n) => `${big(n)} tokens`}
          total={`${big(data.totals.tokens)} en total`}
          format={big}
          unknown={m.noLogs}
        />
      </div>
      <section className="bo-card bo-panel" aria-labelledby="bo-top-title">
        <h2 id="bo-top-title">Quién más la usa</h2>
        <p className="bo-faint">Preguntas en {data.days} días</p>
        {top.length ? (
          <Meters
            rows={top.map((u) => ({
              key: u.id,
              label: who(u),
              n: u.chats,
              note: `${big(u.tokens)} tokens`,
            }))}
          />
        ) : (
          <p>Nadie en los logs.</p>
        )}
      </section>
      <div className="bo-pair">
        <Opinions id="downs" title="Respuestas mal valoradas" empty="Ninguna 👎.">
          {downs.map((r) => (
            <RatingItem key={`${r.u.id}-${r.ts}`} rating={r} now={now} who={who(r.u)} />
          ))}
        </Opinions>
        <Opinions
          id="notes"
          title="Mensajes de feedback"
          empty={tracked && shown === "open" ? "Nada abierto." : "Sin mensajes."}
          filter={
            tracked && (
              <div
                className="bo-segmented bo-note-filter"
                role="group"
                aria-label="Filtrar mensajes"
              >
                {FILTERS.map((f) => (
                  <button
                    key={f.id}
                    type="button"
                    aria-pressed={shown === f.id}
                    onClick={() => setShown(f.id)}
                  >
                    {f.label}{" "}
                    <span className="bo-count">
                      {notes.filter((n) => shows(n, f.id)).length}
                    </span>
                  </button>
                ))}
              </div>
            )
          }
        >
          {listed.map((n) => (
            <NoteItem
              key={`${n.u.id}-${n.ts}`}
              note={n}
              sections={data.sections}
              now={now}
              who={who(n.u)}
              onMark={onMark}
            />
          ))}
        </Opinions>
      </div>
    </>
  );
}

function Opinions({
  id,
  title,
  empty,
  filter,
  children,
}: {
  id: string;
  title: string;
  empty: string;
  filter?: ReactNode;
  children: ReactNode[];
}) {
  const [all, setAll] = useState(false);
  return (
    <section className="bo-card bo-panel" aria-labelledby={`bo-${id}-title`}>
      <h2 id={`bo-${id}-title`}>{title}</h2>
      {filter}
      {children.length ? (
        <ul className="bo-ratings">{all ? children : children.slice(0, SHOWN)}</ul>
      ) : (
        <p className="bo-faint">{empty}</p>
      )}
      {!all && children.length > SHOWN && (
        <button
          type="button"
          className="bo-button bo-button-quiet"
          onClick={() => setAll(true)}
        >
          Ver {children.length - SHOWN} más
        </button>
      )}
    </section>
  );
}
