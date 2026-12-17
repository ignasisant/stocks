import type { Snapshot } from "./api.ts";
import { Activation } from "./Activation.tsx";
import { Bars } from "./Bars.tsx";
import { Health } from "./Health.tsx";
import { Origins } from "./Origins.tsx";
import { Tiktok } from "./Tiktok.tsx";
import { big, money, num } from "./format.ts";

const plural = (n: number, one: string, many: string) =>
  `${num(n)} ${n === 1 ? one : many}`;

export function Overview({ data, now }: { data: Snapshot; now: number }) {
  const t = data.totals;
  const noLogs = data.logs.status === "error";
  // Truncated logs undercount the oldest days: say "at least".
  const atLeast = data.logs.status === "truncated" ? "≥ " : "";
  const fromLogs = (n: number) => (noLogs ? "—" : `${atLeast}${num(n)}`);
  const days = data.daily.map((d) => d.day);
  const share = t.accounts ? Math.round((t.imported / t.accounts) * 100) : 0;
  // What "Cuentas" holds, and what it leaves out, so it squares with the table.
  const apart = [
    data.source === "bucket"
      ? t.deleted && plural(t.deleted, "borrada", "borradas")
      : t.accounts !== t.with_files &&
        `${num(t.with_files)} con carpeta en la copia local`,
    t.tests && `${plural(t.tests, "de prueba", "de prueba")} aparte`,
  ].filter(Boolean);
  const perActive = (n: number) => (t.mau ? n / t.mau : 0);
  const p = t.prev;
  // The logs only reach back to their oldest line: a comparison that starts
  // before it has no figures, and must not show a zero.
  const back = (n: number) =>
    new Date(Date.parse(`${data.today}T00:00:00Z`) - n * 864e5)
      .toISOString()
      .slice(0, 10);
  const reach = (n: number) =>
    !noLogs && !!data.logs.oldest && data.logs.oldest.slice(0, 10) <= back(n);
  const lastMonth = reach(2 * data.days - 1) ? p : undefined;
  // Landing views: "—" when the read failed or predates visits, "≥" when cut.
  const visitsOk = data.visits !== undefined && data.visits.status !== "error";
  const landingViews = visitsOk ? data.visits?.human : undefined;
  const landingAtLeast = data.visits?.status === "truncated" ? "≥ " : "";
  const visitsSub = visitsOk ? data.visits : undefined;
  const oneDecimal = new Intl.NumberFormat("es-ES", { maximumFractionDigits: 1 });

  return (
    <section className="bo-overview" aria-label="Resumen">
      <dl className="bo-kpis">
        <Kpi
          label="Activas hoy"
          value={fromLogs(t.dau)}
          sub="cuentas con actividad"
          delta={
            noLogs
              ? undefined
              : { cur: t.dau, prev: reach(1) ? p?.dau : undefined, of: "ayer" }
          }
        />
        <Kpi
          label="7 días"
          value={fromLogs(t.wau)}
          sub="activas en la semana"
          delta={
            noLogs
              ? undefined
              : { cur: t.wau, prev: reach(13) ? p?.wau : undefined, of: "7 d antes" }
          }
        />
        <Kpi
          label={`${data.days} días`}
          value={fromLogs(t.mau)}
          sub={`activas de ${num(t.accounts)} cuentas`}
          delta={
            noLogs
              ? undefined
              : {
                  cur: t.mau,
                  prev: lastMonth?.mau,
                  of: `${data.days} d antes`,
                }
          }
        />
        <Kpi
          label="Cuentas"
          value={num(t.accounts)}
          sub={apart.length ? apart.join(" · ") : "todas reales"}
          delta={{ cur: t.accounts, prev: p?.accounts, of: `${data.days} d antes` }}
        />
        <Kpi
          label={`Altas · ${data.days} d`}
          value={num(t.new_30d)}
          sub={`${num(t.new_7d)} en los últimos 7 días`}
          delta={{ cur: t.new_30d, prev: p?.new_30d, of: `${data.days} d antes` }}
        />
        <Kpi
          label={`Vistas de la landing · ${data.days} d`}
          value={
            landingViews === undefined ? "—" : `${landingAtLeast}${num(landingViews)}`
          }
          sub={
            visitsSub === undefined
              ? "sin lectura de los logs"
              : `${num(visitsSub.search ?? 0)} desde buscadores · ${num(visitsSub.from_app ?? 0)} desde la app · ${num(visitsSub.automated ?? 0)} automáticas`
          }
        />
        <Kpi
          label="Importaron cartera"
          value={num(t.imported)}
          sub={`${share} % de las cuentas`}
          delta={{
            cur: t.imported_period,
            prev: lastMonth?.imported,
            of: `${data.days} d antes`,
            what: "importaron en el periodo",
          }}
        />
        <Kpi
          label={`Preguntas a la IA · ${data.days} d`}
          value={fromLogs(t.chats)}
          sub={noLogs ? "sin logs" : `${big(t.tokens)} tokens`}
          delta={
            noLogs
              ? undefined
              : {
                  cur: t.chats,
                  prev: lastMonth?.chats,
                  of: `${data.days} d antes`,
                }
          }
        />
        <Kpi
          label="IA por cuenta activa"
          value={noLogs || !t.mau ? "—" : oneDecimal.format(perActive(t.chats))}
          sub={
            noLogs
              ? "sin logs"
              : `preguntas · ${big(Math.round(perActive(t.tokens)))} tokens${
                  t.usd > 0 ? ` · ${money(t.usd)} en total` : ""
                }`
          }
          delta={
            noLogs || !lastMonth || !lastMonth.mau
              ? undefined
              : {
                  cur: perActive(t.chats),
                  prev: lastMonth.chats / lastMonth.mau,
                  of: `${data.days} d antes`,
                  fmt: (n) => oneDecimal.format(n),
                }
          }
        />
      </dl>

      <div className="bo-charts">
        <Bars
          title="Cuentas activas por día"
          days={days}
          values={data.daily.map((d) => d.active)}
          color="var(--ag-series-1)"
          unit={(n) => plural(n, "activa", "activas")}
          total={`media ${num(avg(data.daily.map((d) => d.active)))}`}
          unknown={noLogs}
        />
        <Bars
          title="Preguntas a la IA por día"
          days={days}
          values={data.daily.map((d) => d.chats)}
          color="var(--ag-series-3)"
          unit={(n) => plural(n, "pregunta", "preguntas")}
          total={`${num(t.chats)} en total`}
          unknown={noLogs}
        />
        <Bars
          title="Altas por día"
          days={days}
          values={data.daily.map((d) => d.signups)}
          color="var(--ag-series-2)"
          unit={(n) => plural(n, "alta", "altas")}
          total={`${num(t.new_30d)} en ${data.days} d`}
        />
      </div>

      <Activation
        funnel={data.funnel}
        cohorts={data.cohorts}
        days={data.days}
        now={now}
      />

      <Origins origins={data.origins} visits={data.visits} days={data.days} />

      <Tiktok origins={data.origins} visits={data.visits} days={data.days} />

      <Health health={data.health} days={data.days} />
    </section>
  );
}

function avg(xs: number[]): number {
  return xs.length ? Math.round(xs.reduce((a, b) => a + b, 0) / xs.length) : 0;
}

type Delta = {
  cur: number | undefined;
  prev: number | undefined;
  /** What the period is compared with: "ayer", "30 d antes"... */
  of: string;
  /** Says what is counted when the measure is not the KPI's own number. */
  what?: string;
  fmt?: (n: number) => string;
};

function Kpi({
  label,
  value,
  sub,
  delta,
}: {
  label: string;
  value: string;
  sub: string;
  delta?: Delta;
}) {
  return (
    <div className="bo-card bo-kpi">
      <dt className="bo-label">{label}</dt>
      <dd className="bo-kpi-value">{value}</dd>
      <dd className="bo-faint">{sub}</dd>
      {delta && <DeltaLine {...delta} />}
    </div>
  );
}

/** "▲ 3 frente a 30 d antes (5)": the same measure over the window before. */
function DeltaLine({ cur, prev, of, what, fmt = num }: Delta) {
  if (cur === undefined) return null;
  if (prev === undefined)
    return <dd className="bo-faint bo-delta">sin logs de {of}</dd>;
  const diff = cur - prev;
  const arrow = diff > 0 ? "▲" : diff < 0 ? "▼" : "=";
  const shown = diff === 0 ? "sin cambio" : `${arrow} ${fmt(Math.abs(diff))}`;
  const tone = diff > 0 ? "up" : diff < 0 ? "down" : "flat";
  return (
    <dd className={`bo-faint bo-delta bo-delta-${tone}`}>
      {shown} · {of}: {fmt(prev)}
      {what ? ` (${what})` : ""}
    </dd>
  );
}
