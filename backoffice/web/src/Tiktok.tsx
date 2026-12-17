import type { Origin, Visits } from "./api.ts";
import { Bars } from "./Bars.tsx";
import { num } from "./format.ts";

/** An account's signup tag is TikTok's: `tiktok`, or one per video (`tiktok-dia3`). */
const fromTiktok = (source: string) => source.startsWith("tiktok");

/**
 * What TikTok brought in the window: landing views, signups and how many of
 * those views signed up, with the daily views beside. Views count the link's
 * tag and also a TikTok referrer without tag.
 */
export function Tiktok({
  origins,
  visits,
  days,
}: {
  origins: Origin[];
  visits: Visits | undefined;
  days: number;
}) {
  const readable =
    visits !== undefined && visits.status !== "error" && visits.tiktok !== undefined;
  const views = readable ? (visits.tiktok ?? 0) : undefined;
  const tagged = readable ? (visits.tiktok_tagged ?? 0) : 0;
  const signups = origins
    .filter((o) => fromTiktok(o.source))
    .reduce((n, o) => n + o.signups, 0);
  const atLeast = visits?.status === "truncated" ? "≥ " : "";
  const rate =
    views && views > 0 ? `${Math.round((signups / views) * 1000) / 10} %` : "—";
  const series = visits?.daily ?? [];
  return (
    <section className="bo-card bo-tiktok" aria-labelledby="bo-tiktok-title">
      <h2 id="bo-tiktok-title">Captación desde TikTok</h2>
      <p className="bo-faint">
        Últimos {days} días. Enlace de la bio: mybrainstock.com/tiktok
      </p>
      <dl className="bo-facts">
        <div>
          <dt className="bo-label">Vistas de la landing</dt>
          <dd>{views === undefined ? "—" : `${atLeast}${num(views)}`}</dd>
        </div>
        <div>
          <dt className="bo-label">Altas</dt>
          <dd>{num(signups)}</dd>
        </div>
        <div>
          <dt className="bo-label">Vista → alta</dt>
          <dd>{rate}</dd>
        </div>
      </dl>
      {readable && views !== undefined && views > tagged ? (
        <p className="bo-faint">
          {num(views - tagged)} de las vistas llegaron sin etiqueta, solo con el origen
          TikTok.
        </p>
      ) : null}
      {readable ? (
        <Bars
          title="Vistas por día"
          days={series.map((d) => d.day)}
          values={series.map((d) => d.tiktok ?? 0)}
          color="var(--ag-series-1)"
          unit={(n) => `${num(n)} ${n === 1 ? "vista" : "vistas"}`}
          total={`${atLeast}${num(views ?? 0)} vistas`}
        />
      ) : (
        <p className="bo-faint">
          Sin lectura de las vistas: aparecen «—» hasta la próxima actualización.
        </p>
      )}
    </section>
  );
}
