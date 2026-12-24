import type { ReactNode } from "react";

import type { Snapshot } from "./api.ts";
import { Bars } from "./Bars.tsx";
import { ago, num } from "./format.ts";
import { healthMetrics } from "./Health.tsx";
import { Figure } from "./Kpi.tsx";
import { metrics, plural, type Metric } from "./metrics.ts";
import { NewsCard } from "./NewsCard.tsx";
import { href, TABS, type TabId } from "./route.ts";
import { ReasonTag } from "./Tag.tsx";
import { reasons, visible } from "./users.ts";

const SHOWN = 5;

/** The first screen: each area's figures, and the way into its tab. */
export function Overview({
  data,
  now,
  onOpen,
  onHandled,
  onSeen,
}: {
  data: Snapshot;
  now: number;
  onOpen: (id: string) => void;
  onHandled: (id: string) => void;
  onSeen: () => void;
}) {
  const m = metrics(data, now);
  const days = data.daily.map((d) => d.day);
  const waiting = visible(
    data.users,
    "attention",
    "",
    { key: "last_active", desc: true },
    now,
  );
  const health = healthMetrics(data.health);
  const failed = data.health?.daily ?? [];

  return (
    <div className="bo-areas">
      <NewsCard data={data} now={now} onOpen={onOpen} onSeen={onSeen} />
      <Area tab="cuentas" figures={[m.accounts, m.imported, m.never]} wide>
        <div className="bo-waiting">
          <div className="bo-bars-head">
            <h3>Requieren atención</h3>
            {waiting.length > SHOWN && (
              <a href={href("cuentas", "attention")}>Ver las {num(waiting.length)}</a>
            )}
          </div>
          {waiting.length ? (
            <ul>
              {waiting.slice(0, SHOWN).map((u) => (
                <li key={u.id}>
                  <button
                    type="button"
                    className="bo-link"
                    title={u.label}
                    onClick={() => onOpen(u.id)}
                  >
                    {u.label}
                  </button>
                  {reasons(u, now).map((r) => (
                    <ReasonTag key={r.id} reason={r} />
                  ))}
                  <span className="bo-faint">{ago(u.last_active, now)}</span>
                  <button
                    type="button"
                    className="bo-button bo-button-quiet"
                    aria-label={`Marcar ${u.label} como atendida`}
                    title="Sale de la lista hasta que le pase algo nuevo"
                    onClick={() => onHandled(u.id)}
                  >
                    Atendida
                  </button>
                </li>
              ))}
            </ul>
          ) : (
            <p className="bo-faint">Ninguna cuenta pendiente.</p>
          )}
        </div>
      </Area>

      <Area tab="uso" figures={[m.dau, m.wau, m.mau]}>
        <Bars
          bare
          title="Cuentas activas por día"
          days={days}
          values={data.daily.map((d) => d.active)}
          color="var(--ag-series-1)"
          unit={(n) => plural(n, "activa", "activas")}
          total=""
          unknown={m.noLogs}
        />
      </Area>

      <Area tab="captacion" figures={[m.views, m.signups, m.conversion]}>
        <Bars
          bare
          title="Altas por día"
          days={days}
          values={data.daily.map((d) => d.signups)}
          color="var(--ag-series-2)"
          unit={(n) => plural(n, "alta", "altas")}
          total=""
        />
      </Area>

      <Area tab="ia" figures={[m.chats, m.perActive, m.votes]}>
        <Bars
          bare
          title="Preguntas por día"
          days={days}
          values={data.daily.map((d) => d.chats)}
          color="var(--ag-series-3)"
          unit={(n) => plural(n, "pregunta", "preguntas")}
          total=""
          unknown={m.noLogs}
        />
      </Area>

      <Area tab="salud" figures={health}>
        {failed.length > 0 ? (
          <Bars
            bare
            title="Llamadas caídas por día"
            days={failed.map((d) => d.day)}
            values={failed.map((d) => d.failed)}
            color="var(--ag-series-4)"
            unit={(n) => plural(n, "llamada", "llamadas")}
            total=""
          />
        ) : (
          <p className="bo-faint">Sin lectura de los logs de salud.</p>
        )}
      </Area>
    </div>
  );
}

function Area({
  tab,
  figures,
  wide,
  children,
}: {
  tab: TabId;
  figures: Metric[];
  wide?: boolean;
  children: ReactNode;
}) {
  const label = TABS.find((t) => t.id === tab)?.label ?? tab;
  return (
    <section
      className={wide ? "bo-card bo-area bo-area-wide" : "bo-card bo-area"}
      aria-labelledby={`bo-area-${tab}`}
    >
      <h2 id={`bo-area-${tab}`}>
        <a href={href(tab)}>
          {label}
          <span aria-hidden="true"> ›</span>
        </a>
      </h2>
      {figures.length > 0 && (
        <dl className="bo-figures">
          {figures.map((f) => (
            <Figure key={f.label} {...f} />
          ))}
        </dl>
      )}
      {children}
    </section>
  );
}
