import type { Snapshot } from "./api.ts";
import { Cohorts } from "./Activation.tsx";
import { Bars } from "./Bars.tsx";
import { num } from "./format.ts";
import { Kpi } from "./Kpi.tsx";
import { Meters } from "./Meters.tsx";
import { metrics, plural } from "./metrics.ts";
import { sectionTotals } from "./users.ts";

const SECTIONS_SHOWN = 12;

/** Who comes back, how often, and to which screens. */
export function Usage({ data, now }: { data: Snapshot; now: number }) {
  const m = metrics(data, now);
  const active = data.daily.map((d) => d.active);
  const mean = active.length
    ? Math.round(active.reduce((a, b) => a + b, 0) / active.length)
    : 0;
  const sections = sectionTotals(data.users).slice(0, SECTIONS_SHOWN);
  return (
    <>
      <dl className="bo-kpis">
        <Kpi {...m.dau} />
        <Kpi {...m.wau} />
        <Kpi {...m.mau} />
      </dl>
      <Bars
        title="Cuentas activas por día"
        days={data.daily.map((d) => d.day)}
        values={active}
        color="var(--ag-series-1)"
        unit={(n) => plural(n, "activa", "activas")}
        total={`media ${num(mean)}`}
        unknown={m.noLogs}
      />
      <div className="bo-pair">
        <Cohorts cohorts={data.cohorts} now={now} />
        <section className="bo-card bo-panel" aria-labelledby="bo-sections-title">
          <h2 id="bo-sections-title">Pantallas más visitadas</h2>
          <p className="bo-faint">
            Visitas en {data.days} días y cuántas cuentas las hicieron
          </p>
          {sections.length ? (
            <Meters
              rows={sections.map((s) => ({
                key: s.page,
                label: data.sections[s.page] ?? s.page,
                n: s.visits,
                note: plural(s.accounts, "cuenta", "cuentas"),
              }))}
            />
          ) : (
            <p>Ninguna visita en los logs.</p>
          )}
        </section>
      </div>
    </>
  );
}
