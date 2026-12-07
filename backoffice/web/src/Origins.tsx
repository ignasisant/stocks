import type { Origin } from "./api.ts";
import { num } from "./format.ts";

/** Where the window's signups said they came from, biggest first. */
export function Origins({ origins, days }: { origins: Origin[]; days: number }) {
  const total = origins.reduce((n, o) => n + o.signups, 0);
  const top = Math.max(1, ...origins.map((o) => o.signups));
  return (
    <section className="bo-card bo-origins" aria-labelledby="bo-origins-title">
      <h2 id="bo-origins-title">De dónde llegan</h2>
      <p className="bo-faint">
        Altas de los últimos {days} días, por la etiqueta de su enlace
      </p>
      {total ? (
        <ul className="bo-meter-list">
          {origins.map((o) => (
            <li key={o.source || "-"}>
              <span>{o.source || "sin etiqueta"}</span>
              <span className="bo-meter" aria-hidden="true">
                <i style={{ width: `${Math.round((o.signups / top) * 100)}%` }} />
              </span>
              <span className="bo-num">
                {num(o.signups)}
                <span className="bo-faint">
                  {" "}
                  · {Math.round((o.signups / total) * 100)} %
                </span>
              </span>
            </li>
          ))}
        </ul>
      ) : (
        <p>Ninguna alta en la ventana.</p>
      )}
      <p className="bo-faint">
        «Sin etiqueta» son las altas sin enlace etiquetado: directas, compartidas o
        anteriores a la etiqueta.
      </p>
    </section>
  );
}
