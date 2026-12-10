import type { Origin, Visits } from "./api.ts";
import { num } from "./format.ts";

/**
 * Where the window's signups said they came from, biggest first, with the
 * landing views each source brought beside them. A source with views and no
 * signups still gets a row: that is the visit that did not sign up.
 */
export function Origins({
  origins,
  visits,
  days,
}: {
  origins: Origin[];
  visits: Visits | undefined;
  days: number;
}) {
  const readable = visits !== undefined && visits.status !== "error";
  const viewsBy = readable
    ? new Map((visits.by_source ?? []).map((v) => [v.source, v.views]))
    : null;
  const sources = new Set([
    ...origins.map((o) => o.source),
    ...(viewsBy?.keys() ?? []),
  ]);
  const rows = [...sources]
    .map((source) => ({
      source,
      signups: origins.find((o) => o.source === source)?.signups ?? 0,
      views: viewsBy ? (viewsBy.get(source) ?? 0) : undefined,
    }))
    .sort(
      (a, b) =>
        b.signups - a.signups ||
        (b.views ?? 0) - (a.views ?? 0) ||
        a.source.localeCompare(b.source),
    );
  const total = rows.reduce((n, o) => n + o.signups, 0);
  const top = Math.max(1, ...rows.map((o) => o.signups));
  // A truncated read undercounts the oldest days: say "at least".
  const atLeast = visits?.status === "truncated" ? "≥ " : "";
  const viewsText = (n: number | undefined) =>
    n === undefined ? "—" : `${atLeast}${num(n)}`;
  return (
    <section className="bo-card bo-origins" aria-labelledby="bo-origins-title">
      <h2 id="bo-origins-title">De dónde llegan</h2>
      <p className="bo-faint">
        Altas y vistas de la landing de los últimos {days} días, por la etiqueta de su
        enlace
      </p>
      {rows.length ? (
        <ul className="bo-meter-list">
          {rows.map((o) => (
            <li key={o.source || "-"}>
              <span>{o.source || "sin etiqueta"}</span>
              <span className="bo-meter" aria-hidden="true">
                <i style={{ width: `${Math.round((o.signups / top) * 100)}%` }} />
              </span>
              <span className="bo-num">
                {num(o.signups)} {o.signups === 1 ? "alta" : "altas"}
                {total ? (
                  <span className="bo-faint">
                    {" "}
                    · {Math.round((o.signups / total) * 100)} %
                  </span>
                ) : null}
                <span className="bo-faint">
                  {" "}
                  · {viewsText(o.views)} {o.views === 1 ? "vista" : "vistas"}
                </span>
              </span>
            </li>
          ))}
        </ul>
      ) : (
        <p>Ninguna alta ni vista en la ventana.</p>
      )}
      {!readable && (
        <p className="bo-faint">
          Sin lectura de las vistas de la landing: aparecen «—» hasta la próxima
          actualización.
        </p>
      )}
      <p className="bo-faint">
        «Sin etiqueta» son las altas y vistas sin enlace etiquetado: directas,
        compartidas o anteriores a la etiqueta. Las vistas cuentan cargas de la landing
        hechas por personas; las automáticas no entran.
      </p>
    </section>
  );
}
