import type { Snapshot } from "./api.ts";
import { Activation } from "./Activation.tsx";
import { Bars } from "./Bars.tsx";
import { Origins } from "./Origins.tsx";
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
  const oneDecimal = new Intl.NumberFormat("es-ES", { maximumFractionDigits: 1 });

  return (
    <section className="bo-overview" aria-label="Resumen">
      <dl className="bo-kpis">
        <Kpi label="Activas hoy" value={fromLogs(t.dau)} sub="cuentas con actividad" />
        <Kpi label="7 días" value={fromLogs(t.wau)} sub="activas en la semana" />
        <Kpi
          label={`${data.days} días`}
          value={fromLogs(t.mau)}
          sub={`activas de ${num(t.accounts)} cuentas`}
        />
        <Kpi
          label="Cuentas"
          value={num(t.accounts)}
          sub={apart.length ? apart.join(" · ") : "todas reales"}
        />
        <Kpi
          label={`Altas · ${data.days} d`}
          value={num(t.new_30d)}
          sub={`${num(t.new_7d)} en los últimos 7 días`}
        />
        <Kpi
          label="Importaron cartera"
          value={num(t.imported)}
          sub={`${share} % de las cuentas`}
        />
        <Kpi
          label={`Preguntas a la IA · ${data.days} d`}
          value={fromLogs(t.chats)}
          sub={noLogs ? "sin logs" : `${big(t.tokens)} tokens`}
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

      <Origins origins={data.origins} days={data.days} />
    </section>
  );
}

function avg(xs: number[]): number {
  return xs.length ? Math.round(xs.reduce((a, b) => a + b, 0) / xs.length) : 0;
}

function Kpi({ label, value, sub }: { label: string; value: string; sub: string }) {
  return (
    <div className="bo-card bo-kpi">
      <dt className="bo-label">{label}</dt>
      <dd className="bo-kpi-value">{value}</dd>
      <dd className="bo-faint">{sub}</dd>
    </div>
  );
}
