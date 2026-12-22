import { useEffect, useRef, useState, type ReactNode } from "react";

import type { Rating, Snapshot, User } from "./api.ts";
import { Bars } from "./Bars.tsx";
import { ago, big, day, full, lastDays, money, num } from "./format.ts";
import { groupTimeline } from "./timeline.ts";
import { imported, neverImported } from "./users.ts";

/** The reasons the app's 👎 offers, as it words them. */
const REASONS: Record<string, string> = {
  made_up: "Supuso en vez de buscarlo",
  wrong: "Datos o cifras incorrectos",
  missed: "No respondió a lo que pregunté",
  other: "Otro motivo",
};

const NO_BROWSER =
  "El navegador no se identificó: un script, una prueba o un cliente sin user-agent";

const hour = new Intl.DateTimeFormat("es-ES", { hour: "2-digit", minute: "2-digit" });

const TICKERS_SHOWN = 24;
const SECTIONS_SHOWN = 10;

type Props = { user: User; data: Snapshot; now: number; onClose: () => void };

/** Newest first; the rest wait behind a button so the activity stays in reach. */
const RATINGS_SHOWN = 5;

export function UserDetail({ user: u, data, now, onClose }: Props) {
  const ref = useRef<HTMLDialogElement>(null);
  const [allRatings, setAllRatings] = useState(false);

  useEffect(() => {
    const dialog = ref.current;
    if (dialog && !dialog.open) dialog.showModal();
  }, []);

  const days = lastDays(data.today, data.days);
  const byDay = new Map(u.ai_by_day.map((d) => [d.day, d]));
  const sections = Object.entries(u.pages).slice(0, SECTIONS_SHOWN);
  const topSection = sections[0]?.[1] ?? 1;
  const groups = groupTimeline(u.timeline, data.sections, now);
  const lastImport = u.imports.reduce<User["imports"][number] | undefined>(
    (a, b) => (!a || b.ts > a.ts ? b : a),
    undefined,
  );

  return (
    // Esc closes it natively; the click is only the backdrop's.
    // oxlint-disable-next-line jsx-a11y/click-events-have-key-events, jsx-a11y/no-noninteractive-element-interactions
    <dialog
      ref={ref}
      className="bo-drawer"
      aria-labelledby="bo-drawer-title"
      onClose={onClose}
      onClick={(e) => {
        // A click on the backdrop lands on the dialog element itself.
        if (e.target === e.currentTarget) e.currentTarget.close();
      }}
    >
      <div className="bo-drawer-body">
        <header className="bo-drawer-head">
          <div>
            <h2 id="bo-drawer-title">{u.label}</h2>
            {u.id !== "owner" && <p className="bo-faint">{u.id}</p>}
            {u.guessed && (
              <p className="bo-faint">
                E-mail deducido del nombre de su carpeta (la cuenta ya no tiene ajustes
                guardados).
              </p>
            )}
            {u.pseudonym && (
              <p className="bo-faint">
                Seudónimo de los logs de prod sin resolver: probablemente una cuenta ya
                listada. Con AUTH_COOKIE_SECRET se une a ella.
              </p>
            )}
            {u.test && (
              <p className="bo-faint">Cuenta de prueba: fuera de todos los totales.</p>
            )}
          </div>
          <button
            type="button"
            className="bo-button bo-button-quiet"
            onClick={() => ref.current?.close()}
            aria-label="Cerrar"
          >
            Cerrar
          </button>
        </header>

        <dl className="bo-facts">
          <Fact label="Alta" title={full(u.first_seen)}>
            {u.first_seen ? `${u.estimated ? "≈ " : ""}${day(u.first_seen, now)}` : "—"}
          </Fact>
          <Fact label="Origen">{u.source || "sin etiqueta"}</Fact>
          <Fact label="Nombre">{u.name || "sin respuesta"}</Fact>
          <Fact label="Nacimiento">{u.birth || "sin respuesta"}</Fact>
          <Fact label="Nos conoció por">{u.heard || "sin respuesta"}</Fact>
          <Fact label="Último uso" title={full(u.last_active)}>
            {ago(u.last_active, now)}
          </Fact>
          <Fact label="Días activos">
            {u.active_days_30} en {data.days} d · {u.active_days_7} en 7 d
          </Fact>
          <Fact label="Aperturas de la app">{num(u.launches)}</Fact>
          <Fact label="Último inicio de sesión">
            {u.last_login ? day(u.last_login, now) : "—"}
          </Fact>
          <Fact label="Push">
            {u.push
              ? `${u.push} dispositivo${u.push === 1 ? "" : "s"}`
              : u.gone
                ? "—"
                : "No"}
          </Fact>
          <Fact label="Zonas de compra">
            {u.setup ? (u.setup.buy_zones ? num(u.setup.buy_zones) : "No") : "—"}
          </Fact>
          <Fact label="Checklist de entrada">
            {u.setup ? (u.setup.checklist ? num(u.setup.checklist) : "No") : "—"}
          </Fact>
          <Fact label="Reglas de salida">
            {u.setup ? (u.setup.exit_rules ? num(u.setup.exit_rules) : "No") : "—"}
          </Fact>
          <Fact label="Mi plan">{u.setup ? (u.setup.plan ? "Sí" : "No") : "—"}</Fact>
          <Fact label="Resumen diario">
            {u.setup ? (u.setup.briefing ? "Activado" : "Apagado") : "—"}
          </Fact>
        </dl>

        {u.devices.length > 0 && (
          <section>
            <h3>Dispositivos</h3>
            <ul className="bo-list">
              {u.devices.map((d) => (
                <li key={d.device}>
                  <span title={d.device ? undefined : NO_BROWSER}>
                    {d.device || "Sin navegador conocido"}
                    {d.sessions > 1 && (
                      <span className="bo-faint"> · {d.sessions} sesiones</span>
                    )}
                  </span>
                  <span className="bo-faint" title={full(d.seen)}>
                    visto {ago(d.seen, now)} · desde {day(d.created, now)}
                  </span>
                </li>
              ))}
            </ul>
          </section>
        )}

        <section>
          <h3>Cartera</h3>
          {u.gone ? (
            // No folder read: only the logs speak, and only for their window.
            <p>
              {imported(u) ? (
                "Importó"
              ) : neverImported(u) ? (
                <span className="bo-warn-text">Nunca ha importado su cartera.</span>
              ) : (
                "Sin datos"
              )}
              {lastImport && (
                <span className="bo-faint">
                  {" "}
                  · {lastImport.broker || "?"}, {day(lastImport.ts, now)}
                </span>
              )}
              <span className="bo-faint">
                {" "}
                · su carpeta no está en{" "}
                {data.source === "bucket" ? "el bucket" : "la copia local"}
              </span>
            </p>
          ) : u.import || u.imports.length ? (
            <>
              <p>
                {num(u.book.positions)} posiciones · {num(u.book.transactions)}{" "}
                movimientos
                {u.import && (
                  <span className="bo-faint">
                    {" "}
                    · último import {u.import.broker || "?"}, {day(u.import.at, now)} (
                    {num(u.import.rows)} filas)
                  </span>
                )}
              </p>
              {u.book.tickers.length > 0 && (
                <p className="bo-tickers">
                  {u.book.tickers.slice(0, TICKERS_SHOWN).join(" · ")}
                  {u.book.tickers.length > TICKERS_SHOWN &&
                    ` y ${u.book.tickers.length - TICKERS_SHOWN} más`}
                </p>
              )}
            </>
          ) : (
            <p className="bo-warn-text">Nunca ha importado su cartera.</p>
          )}
        </section>

        <section>
          <h3>IA</h3>
          <p>
            {num(u.chats)} preguntas · {big(u.tokens)} tokens ·{" "}
            {u.usd > 0 ? money(u.usd) : "0 $"}
            {u.unpriced > 0 && (
              <span className="bo-faint">
                {" "}
                ({num(u.unpriced)} sin precio, modelos gratis)
              </span>
            )}
          </p>
          {u.chats > 0 && (
            <Bars
              title="Preguntas por día"
              days={days}
              values={days.map((d) => byDay.get(d)?.chats ?? 0)}
              color="var(--ag-series-3)"
              unit={(n) => `${num(n)} pregunta${n === 1 ? "" : "s"}`}
              total={`${num(u.chats)} en total`}
            />
          )}
        </section>

        {sections.length > 0 && (
          <section>
            <h3>Dónde pasa el tiempo</h3>
            <ul className="bo-meter-list">
              {sections.map(([page, visits]) => (
                <li key={page}>
                  <span title={page}>{data.sections[page] ?? page}</span>
                  <span className="bo-meter" aria-hidden="true">
                    <i style={{ width: `${(visits / topSection) * 100}%` }} />
                  </span>
                  <span className="bo-num">{num(visits)}</span>
                </li>
              ))}
            </ul>
          </section>
        )}

        <section>
          <h3>Valoraciones de la IA</h3>
          <p>
            👍 {u.thumbs_up} · 👎 {u.thumbs_down}
          </p>
          {u.ratings.length > 0 && (
            <ul className="bo-ratings">
              {(allRatings ? u.ratings : u.ratings.slice(0, RATINGS_SHOWN)).map((r) => (
                <RatingItem key={`${r.ts}-${r.question}`} rating={r} now={now} />
              ))}
            </ul>
          )}
          {!allRatings && u.ratings.length > RATINGS_SHOWN && (
            <button
              type="button"
              className="bo-button bo-button-quiet"
              onClick={() => setAllRatings(true)}
            >
              Ver las {u.ratings.length - RATINGS_SHOWN} anteriores
            </button>
          )}
        </section>

        <section>
          <h3>Mensajes de feedback</h3>
          {u.feedback.length > 0 ? (
            <ul className="bo-notes">
              {u.feedback.map((n) => (
                <li key={`${n.ts}-${n.kind}`}>
                  <span className="bo-faint">
                    {day(n.ts, now)} · {n.kind}
                    {n.stars ? ` · ${"★".repeat(n.stars)}` : ""}
                    {n.page ? ` · ${data.sections[n.page] ?? n.page}` : ""}
                  </span>
                  {n.text && <q>{n.text}</q>}
                </li>
              ))}
            </ul>
          ) : (
            <p className="bo-faint">Sin mensajes.</p>
          )}
        </section>

        <section>
          <h3>Actividad reciente</h3>
          {groups.length ? (
            <div className="bo-days">
              {groups.map((g) => (
                <section key={g.day} aria-label={g.title}>
                  <h4 className="bo-label">{g.title}</h4>
                  <ol className="bo-timeline">
                    {g.entries.map((e) => (
                      <li key={`${e.last}-${e.event}`}>
                        <time dateTime={e.last} title={full(e.last)}>
                          {e.count > 1
                            ? `${hour.format(new Date(e.first))}–${hour.format(new Date(e.last))}`
                            : hour.format(new Date(e.last))}
                        </time>
                        <span>
                          {e.label}
                          {e.count > 1 && <span className="bo-faint"> ×{e.count}</span>}
                        </span>
                        {e.details.length > 0 && (
                          <span className="bo-faint">{e.details.join(" · ")}</span>
                        )}
                      </li>
                    ))}
                  </ol>
                </section>
              ))}
            </div>
          ) : (
            <p className="bo-faint">Nada en los logs de {data.days} días.</p>
          )}
        </section>
      </div>
    </dialog>
  );
}

function RatingItem({ rating: r, now }: { rating: Rating; now: number }) {
  const down = r.vote === "down";
  return (
    <li className={down ? "bo-rating bo-rating-down" : "bo-rating"}>
      <span className="bo-faint">
        <span aria-label={down ? "No útil" : "Útil"}>{down ? "👎" : "👍"}</span>{" "}
        <time dateTime={r.ts} title={full(r.ts)}>
          {day(r.ts, now)}
        </time>
        {r.reason && ` · ${REASONS[r.reason] ?? r.reason}`}
        {r.provider && ` · ${r.provider}`}
      </span>
      {r.question && <q className="bo-rating-q">{r.question}</q>}
      {r.text && <p className="bo-rating-note">«{r.text}»</p>}
      {r.answer && (
        <details>
          <summary>Respuesta</summary>
          <p className="bo-rating-answer">{r.answer}</p>
        </details>
      )}
    </li>
  );
}

function Fact({
  label,
  title,
  children,
}: {
  label: string;
  title?: string;
  children: ReactNode;
}) {
  return (
    <div title={title}>
      <dt className="bo-label">{label}</dt>
      <dd>{children}</dd>
    </div>
  );
}
