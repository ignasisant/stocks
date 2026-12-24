import type { CSSProperties } from "react";

import type { Cohort, Funnel as FunnelData } from "./api.ts";
import { day, num } from "./format.ts";

const pct = (n: number, of: number) => (of ? Math.round((n / of) * 100) : 0);

/** The window's signups step by step. */
export function Funnel({ funnel: f, days }: { funnel: FunnelData; days: number }) {
  const steps = [
    { label: "Se dieron de alta", n: f.signups, of: f.signups, note: "" },
    { label: "Terminaron el asistente", n: f.wizard, of: f.signups, note: "" },
    { label: "Llegaron a Importar", n: f.opened, of: f.signups, note: "" },
    { label: "Tienen cartera", n: f.imported, of: f.signups, note: "" },
    { label: "Preguntaron a la IA", n: f.asked, of: f.signups, note: "" },
    {
      label: "Volvieron tras la 1.ª semana",
      n: f.returned,
      of: f.eligible,
      note: `de ${num(f.eligible)} con la semana cumplida`,
    },
  ];

  return (
    <section className="bo-card bo-funnel" aria-labelledby="bo-funnel-title">
      <h2 id="bo-funnel-title">Activación</h2>
      <p className="bo-faint">
        Altas de los últimos {days} días (sin cuentas de prueba)
      </p>
      {f.signups ? (
        <ol>
          {steps.map((s) => (
            <li key={s.label}>
              <span>{s.label}</span>
              <span className="bo-meter" aria-hidden="true">
                <i style={{ width: `${pct(s.n, s.of)}%` }} />
              </span>
              <span className="bo-num bo-funnel-n">
                {num(s.n)}
                {s.n !== s.of || s.note ? (
                  <span className="bo-faint"> · {pct(s.n, s.of)} %</span>
                ) : null}
              </span>
              {s.note && <span className="bo-faint bo-funnel-note">{s.note}</span>}
            </li>
          ))}
        </ol>
      ) : (
        <p>Ninguna alta en la ventana.</p>
      )}
    </section>
  );
}

/** Week by week, how much of each signup group came back. */
export function Cohorts({ cohorts, now }: { cohorts: Cohort[]; now: number }) {
  const width = Math.max(0, ...cohorts.map((c) => c.weeks.length));
  return (
    <section className="bo-card bo-cohorts" aria-labelledby="bo-cohorts-title">
      <h2 id="bo-cohorts-title">Retención por semana de alta</h2>
      <p className="bo-faint">
        Qué parte de cada grupo usó la app en su semana 0, 1, 2…; más tenues, las
        semanas aún en curso.
      </p>
      {cohorts.length ? (
        <div className="bo-table-wrap">
          <table className="bo-heat">
            <thead>
              <tr>
                <th scope="col">Semana de alta</th>
                <th scope="col" className="bo-num">
                  Altas
                </th>
                {Array.from({ length: width }, (_, k) => (
                  <th key={k} scope="col" className="bo-num">
                    S{k}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {cohorts.map((c) => (
                <tr key={c.week}>
                  <th scope="row">{day(c.week, now)}</th>
                  <td className="bo-num">{num(c.size)}</td>
                  {Array.from({ length: width }, (_, k) => {
                    const w = c.weeks[k];
                    if (!w) return <td key={k} aria-label="Semana aún no alcanzada" />;
                    const p = pct(w.active, w.eligible);
                    return (
                      <td
                        key={k}
                        className={w.open ? "bo-num bo-heat-open" : "bo-num"}
                        style={{ "--p": p / 100 } as CSSProperties}
                        title={`${num(w.active)} de ${num(w.eligible)} activas en su semana ${k}${w.open ? " (en curso)" : ""}`}
                      >
                        {p} %
                      </td>
                    );
                  })}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : (
        <p>Sin altas con fecha en la ventana.</p>
      )}
    </section>
  );
}
