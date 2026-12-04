/**
 * "Did it work?" under an app's connector steps — Profile's MCP tab and the
 * wizard's connect screen.
 *
 * The server can see a connection arrive, but not a reader who followed the
 * steps and got nowhere: no request ever reaches it from a menu that was not
 * where the steps said, a plan that has no such option, or an address pasted
 * into a chat. Those are the failures this asks about. The answer goes to
 * `POST /connections/outcome`, which logs it beside the connections the
 * account actually holds (`connector.outcome`, `stocks logs connector`) and
 * files a "no" with the in-app feedback, note included, for triage.
 *
 * One answer per app and screen on this device (`localStorage`), so the
 * question does not come back on every visit; "change" asks again, for the
 * reader whose "no" turned into a "yes" later.
 */

import { useEffect, useState } from "react";
import type { Outcome } from "../api.gen";
import { send } from "./api";
import { useLang, useT } from "./i18n";
import { ToggleChip } from "../ui/Toggle";

/** Why it did not work — `routes.connections.Reason`. */
const REASONS = ["not_found", "error", "plan", "no_answer", "other"] as const;
type Reason = (typeof REASONS)[number];

/** Literal keys, so `test_frontend_i18n_keys` sees every one. */
const REASON_KEY: Record<Reason, string> = {
  not_found: "profile.outcome_r_not_found",
  error: "profile.outcome_r_error",
  plan: "profile.outcome_r_plan",
  no_answer: "profile.outcome_r_no_answer",
  other: "profile.outcome_r_other",
};

type Src = "profile" | "tour";
type Answer = "yes" | "no";

const KEPT = "ag.mcp.outcome";

function keyOf(app: Outcome["app"], src: Src): string {
  return `${KEPT}.${src}.${app}`;
}

export function readAnswer(app: Outcome["app"], src: Src): Answer | null {
  try {
    const v = localStorage.getItem(keyOf(app, src));
    return v === "yes" || v === "no" ? v : null;
  } catch {
    return null;
  }
}

function keepAnswer(app: Outcome["app"], src: Src, answer: Answer | null): void {
  try {
    if (answer) localStorage.setItem(keyOf(app, src), answer);
    else localStorage.removeItem(keyOf(app, src));
  } catch {
    // A private window: the answer lasts as long as the page.
  }
}

export function ConnectorOutcome({
  app,
  src,
  copied = false,
}: {
  app: Outcome["app"];
  src: Src;
  /** Whether the address or command was copied on this screen. */
  copied?: boolean;
}) {
  const t = useT();
  const lang = useLang();
  const [answered, setAnswered] = useState<Answer | null>(() => readAnswer(app, src));
  const [asking, setAsking] = useState(false);
  const [reason, setReason] = useState<Reason | null>(null);
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState(false);

  // Another app picked on the same card: its own answer, or the question.
  useEffect(() => {
    setAnswered(readAnswer(app, src));
    setAsking(false);
    setReason(null);
    setNote("");
    setFailed(false);
  }, [app, src]);

  const submit = (worked: boolean) => {
    setBusy(true);
    setFailed(false);
    const body = {
      app,
      worked,
      src,
      copied,
      lang,
      ...(worked ? {} : { reason: reason ?? "other", note: note.trim() }),
    };
    send("POST", "/connections/outcome", body, { touches: [] }).then(
      () => {
        const answer: Answer = worked ? "yes" : "no";
        keepAnswer(app, src, answer);
        setAnswered(answer);
        setAsking(false);
        setBusy(false);
      },
      () => {
        setFailed(true);
        setBusy(false);
      },
    );
  };

  if (answered) {
    return (
      <div className="ag-outcome ag-outcome-row" role="status">
        <span className="ag-outcome-done">
          {answered === "yes"
            ? t("profile.outcome_thanks_yes")
            : t("profile.outcome_thanks_no")}
        </span>{" "}
        <button
          type="button"
          className="ag-tour-quiet"
          onClick={() => {
            keepAnswer(app, src, null);
            setAnswered(null);
          }}
        >
          {t("profile.outcome_change")}
        </button>
      </div>
    );
  }

  return (
    <div className="ag-outcome">
      <div className="ag-outcome-ask">
        <span className="ag-outcome-q">{t("profile.outcome_q")}</span>
        <ToggleChip on={false} disabled={busy} onClick={() => submit(true)}>
          {t("profile.outcome_yes")}
        </ToggleChip>
        <ToggleChip on={asking} disabled={busy} onClick={() => setAsking(true)}>
          {t("profile.outcome_no")}
        </ToggleChip>
      </div>
      {asking && (
        <div className="ag-outcome-why">
          <span className="ag-outcome-q">{t("profile.outcome_why")}</span>
          <div className="ag-outcome-reasons">
            {REASONS.map((r) => (
              <ToggleChip
                key={r}
                on={reason === r}
                disabled={busy}
                onClick={() => setReason(r)}
              >
                {t(REASON_KEY[r])}
              </ToggleChip>
            ))}
          </div>
          <textarea
            className="ag-wz-text"
            rows={2}
            maxLength={500}
            value={note}
            placeholder={t("profile.outcome_note_ph")}
            aria-label={t("profile.outcome_note_ph")}
            onChange={(event) => setNote(event.target.value)}
          />
          <div className="ag-outcome-send">
            <button
              type="button"
              className="ag-tour-quiet"
              disabled={busy || reason === null}
              onClick={() => submit(false)}
            >
              {t("profile.outcome_send")}
            </button>
            {failed && (
              <span className="ag-outcome-fail">{t("profile.outcome_failed")}</span>
            )}
          </div>
        </div>
      )}
      {failed && !asking && (
        <span className="ag-outcome-fail">{t("profile.outcome_failed")}</span>
      )}
    </div>
  );
}
