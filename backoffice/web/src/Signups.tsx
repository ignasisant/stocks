import type { Snapshot } from "./api.ts";
import { broken, faultText } from "./faults.ts";
import { day, num } from "./format.ts";
import { bookOutcome, screens, wizardOutcome, type Outcome } from "./signups.ts";

const TONES: Record<Outcome["tone"], string | undefined> = {
  ok: undefined,
  warn: "bo-warn-text",
  down: "bo-down-text",
  none: "bo-faint",
};

const Said = ({ text, tone }: Outcome) => <span className={TONES[tone]}>{text}</span>;

/** Each signup of the window and how far it got, then the wizard by question. */
export function Signups({
  data,
  now,
  onOpen,
}: {
  data: Snapshot;
  now: number;
  onOpen: (id: string) => void;
}) {
  const joined = data.users
    .filter((u) => u.joined)
    .sort((a, b) => b.first_seen.localeCompare(a.first_seen));
  const rows = screens(joined);
  return (
    <div className="bo-pair">
      <section className="bo-card bo-panel" aria-labelledby="bo-signups-title">
        <h2 id="bo-signups-title">Dónde se queda cada alta</h2>
        <p className="bo-faint">
          Altas de los últimos {data.days} días, según los logs
        </p>
        {joined.length ? (
          <div className="bo-table-wrap">
            <table className="bo-plain bo-signups">
              <thead>
                <tr>
                  <th scope="col">Cuenta</th>
                  <th scope="col">Alta</th>
                  <th scope="col">Asistente</th>
                  <th scope="col">Cartera</th>
                </tr>
              </thead>
              <tbody>
                {joined.map((u) => (
                  <tr key={u.id}>
                    <th scope="row">
                      <button
                        type="button"
                        className="bo-link"
                        title={u.label}
                        onClick={() => onOpen(u.id)}
                      >
                        {u.label}
                      </button>
                    </th>
                    <td>{day(u.first_seen, now)}</td>
                    <td>
                      <Said {...wizardOutcome(u.wizard)} />
                    </td>
                    <td>
                      <Said {...bookOutcome(u)} />
                      {broken(u) > 0 && (
                        <span className="bo-down-text bo-below">
                          {faultText(u.faults ?? {})}
                        </span>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <p>Ninguna alta en la ventana.</p>
        )}
      </section>

      <section className="bo-card bo-panel" aria-labelledby="bo-screens-title">
        <h2 id="bo-screens-title">Preguntas del asistente</h2>
        <p className="bo-faint">
          De esas altas: a cuántas se les mostró, cuántas no respondieron y cuántas lo
          dejaron ahí
        </p>
        {rows.length ? (
          <table className="bo-plain">
            <thead>
              <tr>
                <th scope="col">Pregunta</th>
                <th scope="col" className="bo-num">
                  Vieron
                </th>
                <th scope="col" className="bo-num">
                  Sin responder
                </th>
                <th scope="col" className="bo-num">
                  Lo dejaron
                </th>
              </tr>
            </thead>
            <tbody>
              {rows.map((r) => (
                <tr key={r.id}>
                  <th scope="row">{r.label}</th>
                  <td className="bo-num">{num(r.shown)}</td>
                  <td className="bo-num">
                    {r.skipped ? num(r.skipped) : <span className="bo-faint">—</span>}
                  </td>
                  <td className="bo-num">
                    {r.left ? (
                      <span className="bo-warn-text">{num(r.left)}</span>
                    ) : (
                      <span className="bo-faint">—</span>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        ) : (
          <p>Ningún paso del asistente en los logs.</p>
        )}
      </section>
    </div>
  );
}
