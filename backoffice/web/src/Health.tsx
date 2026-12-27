import type { Health as HealthData, User } from "./api.ts";
import { Bars } from "./Bars.tsx";
import { broken, faultText } from "./faults.ts";
import { ago, num } from "./format.ts";
import { Kpi } from "./Kpi.tsx";
import { plural, type Metric } from "./metrics.ts";

const ms = (n: number | null | undefined) =>
  n === null || n === undefined
    ? "—"
    : n >= 1000
      ? `${(n / 1000).toLocaleString("es-ES", { maximumFractionDigits: 1 })} s`
      : `${num(n)} ms`;

const mb = (n: number | null | undefined) =>
  n === null || n === undefined ? "—" : `${num(Math.round(n))} MB`;

/** Calls nobody answered; the slow ones did answer and are told apart. */
const lostCalls = (health: HealthData): number =>
  (health.calls?.by_outcome.timeout ?? 0) + (health.calls?.by_outcome.network ?? 0);

/** What the browser's own vitals call good, so a figure can be read at a glance. */
const NAMES: Record<string, string> = {
  LCP: "Primera imagen (LCP)",
  INP: "Respuesta al toque (INP)",
  CLS: "Saltos de página (CLS)",
  TTFB: "Primer byte (TTFB)",
};

const OUTCOMES: Record<string, string> = {
  slow: "lenta, respondió",
  timeout: "sin respuesta",
  network: "sin conexión",
};

/** Red is for what two accounts or more met: one alone is a bad tab. */
const spread = (users: number | undefined): boolean => (users ?? 0) > 1;

/** The four headline figures; none when the health logs were not read. */
export function healthMetrics(health: HealthData | undefined): Metric[] {
  if (!health || health.status === "error") return [];
  const atLeast = health.status === "truncated" ? "≥ " : "";
  const f = health.freezes;
  const c = health.calls;
  const e = health.errors;
  const last = health.server?.last;
  const lost = lostCalls(health);
  const slow = c?.by_outcome.slow ?? 0;
  return [
    {
      label: "Bloqueos de 1 s o más",
      value: `${atLeast}${num(f?.total ?? 0)}`,
      sub: f?.total
        ? `${plural(f.users, "cuenta", "cuentas")} · mediana ${ms(f.p50_ms)} · p95 ${ms(f.p95_ms)}`
        : "ninguno",
      bad: spread(f?.users),
    },
    {
      label: "Llamadas sin respuesta",
      value: `${atLeast}${num(lost)}`,
      sub:
        [
          lost > 0 &&
            c?.lost_users !== undefined &&
            plural(c.lost_users, "cuenta", "cuentas"),
          slow > 0 && `${plural(slow, "lenta", "lentas")} aparte`,
        ]
          .filter(Boolean)
          .join(" · ") || "ninguna",
      bad: lost > 0 && spread(c?.lost_users ?? c?.users),
    },
    {
      label: `Errores de JavaScript · ${e?.days ?? 7} d`,
      value: `${atLeast}${num(e?.total ?? 0)}`,
      sub:
        (e?.total ? plural(e.users, "cuenta", "cuentas") : "ninguno") +
        (e?.old_build ? ` · ${num(e.old_build)} de builds antiguos aparte` : ""),
      bad: spread(e?.users),
    },
    {
      label: "Memoria del servidor",
      value: last ? mb(last.used_mb) : "—",
      sub: last
        ? last.limit_mb
          ? `de ${mb(last.limit_mb)} · ${Math.round((last.used_mb / last.limit_mb) * 100)} %`
          : "sin límite leído"
        : "sin muestras",
      bad: !!last?.limit_mb && last.used_mb / last.limit_mb > 0.8,
    },
  ];
}

/**
 * How the app held up for the people using it: freezes, calls that hung,
 * script errors, page timings, tab memory by age and the server's own memory.
 * The question is "where is it unhealthy", and an account that met three
 * freezes is one bad tab, not a trend: accounts are counted beside the events,
 * and the last card says which ones they were.
 */
export function Health({
  health,
  days,
  users,
  now,
  onOpen,
}: {
  health: HealthData | undefined;
  days: number;
  users: User[];
  now: number;
  onOpen: (id: string) => void;
}) {
  if (health === undefined) return null;
  if (health.status === "error")
    return (
      <section className="bo-card bo-health" aria-labelledby="bo-health-title">
        <h2 id="bo-health-title">Salud de la app</h2>
        <p className="bo-faint">
          Sin lectura de los logs de salud ({health.error || "error"}): se reintenta en
          la próxima actualización.
        </p>
      </section>
    );
  const daily = health.daily ?? [];
  const dayNames = daily.map((d) => d.day);
  const f = health.freezes;
  const c = health.calls;
  const e = health.errors;
  const last = health.server?.last;
  const seen = (health.vitals?.length ?? 0) + (f?.total ?? 0) + (c?.total ?? 0);
  const hit = users.filter((u) => broken(u) > 0).sort((a, b) => broken(b) - broken(a));
  const topFreeze = Math.max(1, ...(f?.by_page ?? []).map((p) => p.n));
  const topTab = Math.max(1, ...(health.tabs ?? []).map((t) => t.heap_p95 ?? 0));

  return (
    <section className="bo-health" aria-labelledby="bo-health-title">
      <div className="bo-health-head">
        <h2 id="bo-health-title">Salud de la app</h2>
        <p className="bo-faint">
          Lo que los navegadores y el servidor contaron en los últimos {days} días.
          Cuentas = cuántas lo vieron: una sola con muchos casos es una pestaña mala, no
          una tendencia. En rojo, lo que vieron dos o más y lo que pasa de su límite.
        </p>
      </div>

      <dl className="bo-kpis">
        {healthMetrics(health).map((k) => (
          <Kpi key={k.label} {...k} />
        ))}
        {(health.vitals ?? []).map((v) => (
          <Kpi
            key={v.metric}
            label={NAMES[v.metric] ?? v.metric}
            value={
              v.metric === "CLS" ? (v.p75?.toLocaleString("es-ES") ?? "—") : ms(v.p75)
            }
            sub={`p75 · ${v.good} % bueno · ${num(v.n)} cargas`}
            bad={v.good < 75}
          />
        ))}
      </dl>
      {seen === 0 && (
        <p className="bo-faint">
          Aún no hay datos de salud: los navegadores empiezan a enviarlos con el
          despliegue que los incluye.
        </p>
      )}

      <div className="bo-charts">
        <Bars
          title="Bloqueos por día"
          days={dayNames}
          values={daily.map((d) => d.freezes)}
          color="var(--ag-series-3)"
          unit={(n) => plural(n, "bloqueo", "bloqueos")}
          total={`${num(f?.total ?? 0)} en ${days} d`}
        />
        <Bars
          title="Llamadas caídas por día"
          days={dayNames}
          values={daily.map((d) => d.failed)}
          color="var(--ag-series-2)"
          unit={(n) => plural(n, "llamada", "llamadas")}
          total={`${num(lostCalls(health))} en ${days} d`}
        />
        <Bars
          title="Pico de memoria del servidor"
          days={dayNames}
          values={daily.map((d) => Math.round(d.mem_peak_mb ?? 0))}
          color="var(--ag-series-1)"
          unit={(n) => (n ? mb(n) : "sin muestras")}
          total={last ? `ahora ${mb(last.used_mb)}` : "sin muestras"}
          format={mb}
        />
      </div>

      <div className="bo-health-grid">
        {hit.length > 0 && (
          <section className="bo-card bo-health-card">
            <h3>A quién le ha pasado</h3>
            <p className="bo-faint">
              Sin contar las llamadas lentas, que sí respondieron.
            </p>
            <ul className="bo-health-list">
              {hit.map((u) => (
                <li key={u.id}>
                  <button
                    type="button"
                    className="bo-link"
                    title={u.label}
                    onClick={() => onOpen(u.id)}
                  >
                    {u.label}
                  </button>{" "}
                  {u.id === "owner" && <span className="bo-faint">(tú) </span>}
                  <span className="bo-faint">
                    {faultText(u.faults ?? {})} · {ago(u.faults?.recent?.[0]?.ts, now)}
                  </span>
                </li>
              ))}
            </ul>
          </section>
        )}

        {!!f?.by_page.length && (
          <section className="bo-card bo-health-card">
            <h3>Dónde se bloquea</h3>
            <ul className="bo-meter-list">
              {f.by_page.map((p) => (
                <li key={p.page}>
                  <span>{p.page}</span>
                  <span className="bo-meter" aria-hidden="true">
                    <i style={{ width: `${Math.round((p.n / topFreeze) * 100)}%` }} />
                  </span>
                  <span className="bo-num">
                    {num(p.n)} <span className="bo-faint">· p95 {ms(p.p95_ms)}</span>
                  </span>
                </li>
              ))}
            </ul>
            {!!f.blamed.length && (
              <>
                <p className="bo-faint">Lo que el navegador señala:</p>
                <ul className="bo-health-list">
                  {f.blamed.map((b) => (
                    <li key={b.where}>
                      <code>{b.where}</code>{" "}
                      <span className="bo-faint">× {num(b.n)}</span>
                    </li>
                  ))}
                </ul>
              </>
            )}
            {!!f.by_ua.length && (
              <p className="bo-faint">
                En: {f.by_ua.map((u) => `${u.ua} (${num(u.n)})`).join(" · ")}
              </p>
            )}
          </section>
        )}

        {!!c?.top.length && (
          <section className="bo-card bo-health-card">
            <h3>Llamadas que fallan</h3>
            <ul className="bo-health-list">
              {c.top.map((r) => (
                <li key={`${r.path}|${r.outcome}`}>
                  <code>{r.path}</code>{" "}
                  <span className={r.outcome === "slow" ? "bo-faint" : "bo-bad"}>
                    {OUTCOMES[r.outcome] ?? r.outcome} × {num(r.n)}
                  </span>
                </li>
              ))}
            </ul>
          </section>
        )}

        {!!e?.top.length && (
          <section className="bo-card bo-health-card">
            <h3>Errores que se repiten</h3>
            <ul className="bo-health-list">
              {e.top.map((r) => (
                <li key={`${r.exc}|${r.error}|${r.page}`}>
                  <strong>{r.exc}</strong> {r.error || "sin mensaje"}{" "}
                  <span className="bo-faint">
                    · {r.page} × {num(r.n)}
                  </span>
                </li>
              ))}
            </ul>
          </section>
        )}

        {!!health.tabs?.length && (
          <section className="bo-card bo-health-card">
            <h3>Memoria de la pestaña según su edad</h3>
            <p className="bo-faint">
              Si el montón crece con los minutos, algo se acumula. Solo navegadores que
              lo miden (no Safari).
            </p>
            <ul className="bo-meter-list">
              {health.tabs.map((t) => (
                <li key={t.minutes}>
                  <span>
                    {t.minutes < 60 ? `${t.minutes} min` : `${t.minutes / 60} h`}
                  </span>
                  <span className="bo-meter" aria-hidden="true">
                    <i
                      style={{
                        width: `${Math.round(((t.heap_p95 ?? 0) / topTab) * 100)}%`,
                      }}
                    />
                  </span>
                  <span className="bo-num">
                    {mb(t.heap_p50)}{" "}
                    <span className="bo-faint">
                      · p95 {mb(t.heap_p95)} · {num(t.n)} pestañas
                    </span>
                  </span>
                </li>
              ))}
            </ul>
          </section>
        )}
      </div>
    </section>
  );
}
