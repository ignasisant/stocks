import type { Origin, Visits } from "./api.ts";
import { num } from "./format.ts";
import { byOrigin, groupOf, stack } from "./origins.ts";
import { OriginStack } from "./OriginStack.tsx";

/**
 * Where the landing's views came from, day by day, and under the chart what
 * each origin's link brought: views, signups and how many of those views
 * signed up. A source with views and no signups still gets a row: that is the
 * visit that did not sign up. TikTok always has one, its bio link is the
 * channel being tried.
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
    ? byOrigin((visits.by_source ?? []).map((v) => ({ source: v.source, n: v.views })))
    : null;
  const signupsBy = byOrigin(origins.map((o) => ({ source: o.source, n: o.signups })));
  const sources = new Set([...signupsBy.keys(), ...(viewsBy?.keys() ?? []), "tiktok"]);
  const rows = [...sources]
    .map((source) => ({
      source,
      signups: signupsBy.get(source) ?? 0,
      views: viewsBy ? (viewsBy.get(source) ?? 0) : undefined,
    }))
    .sort(
      (a, b) =>
        b.signups - a.signups ||
        (b.views ?? 0) - (a.views ?? 0) ||
        a.source.localeCompare(b.source),
    );
  // A truncated read undercounts the oldest days: say "at least".
  const atLeast = visits?.status === "truncated" ? "≥ " : "";
  const daily = readable ? visits.by_source_daily : undefined;
  const dates = (visits?.daily ?? []).map((d) => d.day);
  const untaggedTiktok = readable
    ? (visits.tiktok ?? 0) - (visits.tiktok_tagged ?? 0)
    : 0;
  return (
    <section className="bo-card bo-origins" aria-labelledby="bo-origins-title">
      <h2 id="bo-origins-title">De dónde llegan</h2>
      <p className="bo-faint">
        Últimos {days} días, por la etiqueta del enlace. Enlace de la bio de TikTok:
        mybrainstock.com/tiktok
      </p>
      {daily ? (
        <OriginStack
          days={dates}
          slices={stack(daily, dates.length)}
          total={`${atLeast}${num(visits?.human ?? 0)} vistas`}
        />
      ) : (
        <p className="bo-faint">
          {readable
            ? "Estos datos aún no traen las vistas por origen y día: reinicia el backoffice y actualiza."
            : "Sin lectura de las vistas de la landing: aparecen «—» hasta la próxima actualización."}
        </p>
      )}
      <table>
        <thead>
          <tr>
            <th scope="col">Origen</th>
            <th scope="col">Vistas</th>
            <th scope="col">Altas</th>
            <th scope="col">Vista → alta</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((o) => (
            <tr key={o.source || "-"}>
              <th scope="row">
                <i
                  className="bo-swatch"
                  style={{ background: groupOf(o.source).color }}
                />
                {o.source || "sin etiqueta"}
              </th>
              <td>{o.views === undefined ? "—" : `${atLeast}${num(o.views)}`}</td>
              <td>{num(o.signups)}</td>
              <td>
                {o.views
                  ? `${num(Math.round((o.signups / o.views) * 1000) / 10)} %`
                  : "—"}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      {untaggedTiktok > 0 ? (
        <p className="bo-faint">
          {num(untaggedTiktok)} de las vistas sin etiqueta tienen TikTok como origen.
        </p>
      ) : null}
      <p className="bo-faint">
        «Sin etiqueta» son las altas y vistas sin enlace etiquetado: directas,
        compartidas o anteriores a la etiqueta. Las vistas cuentan cargas de la landing
        hechas por personas; las automáticas no entran.
      </p>
    </section>
  );
}
