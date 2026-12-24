import { useEffect, useRef, useState } from "react";

import type { User } from "./api.ts";
import { ago, full } from "./format.ts";
import { mailto } from "./mail.ts";
import { ReasonTag, Tag } from "./Tag.tsx";
import { allReasons, cameBack, handledAt, reasons } from "./users.ts";

/** Resolves once kept; rejects when the server did not take it. */
export type Follow = (
  id: string,
  change: { handled?: boolean; note?: string },
) => Promise<void>;

const NOTE_MAX = 2000;

/** Why the account needs a look, and what was done about it. */
export function FollowUp({
  user: u,
  now,
  onFollow,
}: {
  user: User;
  now: number;
  onFollow: Follow;
}) {
  const [note, setNote] = useState(u.followup?.note ?? "");
  const [state, setState] = useState("");
  const kept = useRef(note);
  const typed = useRef(note);
  const why = reasons(u, now);
  const handled = handledAt(u);
  const mail = u.id === "owner" ? "" : mailto(u, why.length ? why : allReasons(u, now));

  const act = async (change: { handled?: boolean; note?: string }, done = "") => {
    setState("");
    try {
      await onFollow(u.id, change);
      setState(done);
    } catch (e) {
      setState(`No se pudo guardar: ${e instanceof Error ? e.message : String(e)}`);
      throw e;
    }
  };

  const save = () => {
    const before = kept.current;
    const text = typed.current.trim();
    if (text === before) return;
    kept.current = text;
    act({ note: text }, "Nota guardada").catch(() => {
      // Still unsaved: leaving the field again retries it.
      kept.current = before;
    });
  };
  // Esc closes the panel without the field ever losing focus.
  const last = useRef(save);
  useEffect(() => {
    last.current = save;
  });
  useEffect(() => () => last.current(), []);

  return (
    <section>
      <h3>Seguimiento</h3>
      <p className="bo-follow-why">
        {why.map((r) => (
          <span key={r.id}>
            <ReasonTag reason={r} /> <span className="bo-faint">{r.hint}</span>
          </span>
        ))}
        {handled && (
          <span title={full(handled)}>
            Atendida {ago(handled, now)}{" "}
            {cameBack(u) ? (
              <Tag tone="up">volvió</Tag>
            ) : (
              <span className="bo-faint">· no ha vuelto desde entonces</span>
            )}
          </span>
        )}
        {!why.length && !handled && (
          <span className="bo-faint">Nada pendiente con esta cuenta.</span>
        )}
      </p>
      <div className="bo-follow-actions">
        {mail && (
          <a
            className="bo-button"
            href={mail}
            title="Abre un borrador en tu programa de correo; no se envía nada desde aquí"
          >
            Escribirle
          </a>
        )}
        {(!handled || why.length > 0) && (
          <button
            type="button"
            className="bo-button bo-button-quiet"
            onClick={() => void act({ handled: true }).catch(() => {})}
          >
            Marcar como atendida
          </button>
        )}
        {handled && (
          <button
            type="button"
            className="bo-button bo-button-quiet"
            onClick={() => void act({ handled: false }).catch(() => {})}
          >
            Quitar la marca
          </button>
        )}
      </div>
      <label className="bo-follow-note">
        <span className="bo-label">Nota, solo para ti</span>
        <textarea
          rows={2}
          maxLength={NOTE_MAX}
          value={note}
          onChange={(e) => {
            typed.current = e.target.value;
            setNote(e.target.value);
            setState("");
          }}
          onBlur={save}
        />
      </label>
      <p className="bo-faint" role="status">
        {state}
      </p>
    </section>
  );
}
