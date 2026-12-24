import type { ReactNode } from "react";

import type { Note, NoteStatus, Rating } from "./api.ts";
import { day, full } from "./format.ts";
import { STATUSES } from "./notes.ts";

export type Mark = (note: Note, status: NoteStatus) => void;

/** The reasons the app's 👎 offers, as it words them. */
const REASONS: Record<string, string> = {
  made_up: "Supuso en vez de buscarlo",
  wrong: "Datos o cifras incorrectos",
  missed: "No respondió a lo que pregunté",
  other: "Otro motivo",
};

/** One rated answer; `who` names the account where the list mixes several. */
export function RatingItem({
  rating: r,
  now,
  who,
}: {
  rating: Rating;
  now: number;
  who?: ReactNode;
}) {
  const down = r.vote === "down";
  return (
    <li className={down ? "bo-rating bo-rating-down" : "bo-rating"}>
      {who}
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

/** One message sent from the app's feedback form, and where it stands. */
export function NoteItem({
  note: n,
  sections,
  now,
  who,
  onMark,
}: {
  note: Note;
  sections: Record<string, string>;
  now: number;
  who?: ReactNode;
  onMark: Mark;
}) {
  return (
    <li className="bo-rating">
      {who}
      <span className="bo-faint">
        <time dateTime={n.ts} title={full(n.ts)}>
          {day(n.ts, now)}
        </time>{" "}
        · {n.kind}
        {n.stars ? ` · ${"★".repeat(n.stars)}` : ""}
        {n.page ? ` · ${sections[n.page] ?? n.page}` : ""}
      </span>
      {n.text && <p className="bo-rating-note">{n.text}</p>}
      {n.id && n.status && (
        <div className="bo-segmented bo-note-status" role="group" aria-label="Estado">
          {STATUSES.map((s) => (
            <button
              key={s.id}
              type="button"
              aria-pressed={n.status === s.id}
              onClick={() => onMark(n, s.id)}
            >
              {s.label}
            </button>
          ))}
        </div>
      )}
    </li>
  );
}
