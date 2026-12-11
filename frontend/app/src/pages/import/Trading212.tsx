/**
 * "Connect Trading 212": the history through the broker's API instead of a
 * file the reader exports.
 *
 * Trading 212 builds the history on its side and lets one status read through
 * a minute, so this asks once and then asks again on a timer until the file is
 * ready. The file is handed to the page's `stage`, and from there it is any
 * other statement: previewed, tiered, written only on confirm.
 *
 * The secret lives in this component's state and nowhere else: not in the
 * draft shelf, not in a URL, not in the session. It is cleared the moment the
 * history arrives, and on leaving the page the timer stops with it.
 */

import { useEffect, useRef, useState } from "react";
import type { FormEvent } from "react";
import { ApiError } from "../../shell/api";
import { useT } from "../../shell/i18n";
import { Status } from "../../ui/Status";
import { t212Request, t212Status } from "./api";
import { Way } from "./Way";

/** Trading 212 allows one status read a minute; the first can come earlier. */
const FIRST_MS = 12_000;
const EVERY_MS = 61_000;

type Phase =
  | { kind: "idle" }
  | { kind: "asking" }
  | { kind: "waiting" }
  | { kind: "slow"; seconds: number }
  | { kind: "error"; why: Why };

type Why = "bad" | "perm" | "invalid" | "slow" | "unreachable" | "failed";

/** A CSV the server sent back as base64, as the file it was. */
function fileOf(content: string): Blob {
  const binary = atob(content);
  const bytes = Uint8Array.from(binary, (char) => char.charCodeAt(0));
  return new Blob([bytes], { type: "text/csv" });
}

function failure(error: unknown): { why: Why; retry?: number } {
  if (error instanceof ApiError) {
    // 424: Trading 212 refused the key. Never 401 — that is the app's own
    // "session ended", and would sign the reader out.
    if (error.status === 424) return { why: "bad" };
    if (error.status === 403) return { why: "perm" };
    if (error.status === 422) return { why: "invalid" };
    if (error.status === 429) return { why: "slow", retry: error.retryAfter ?? 60 };
    if (error.status === 502) return { why: "unreachable" };
  }
  return { why: "failed" };
}

export function Trading212({
  open,
  onToggle,
  onReady,
}: {
  open: boolean;
  onToggle: () => void;
  /** The history, as a file for the page to stage. */
  onReady: (name: string, blob: Blob) => void;
}) {
  const t = useT();
  const [key, setKey] = useState("");
  const [secret, setSecret] = useState("");
  const [phase, setPhase] = useState<Phase>({ kind: "idle" });
  const timer = useRef<number | undefined>(undefined);
  // A run's identity, so a late answer from a cancelled one is dropped.
  const run = useRef(0);

  const stop = () => {
    run.current += 1;
    window.clearTimeout(timer.current);
  };
  useEffect(() => stop, []);

  const poll = (mine: number, id: number, delay: number) => {
    timer.current = window.setTimeout(async () => {
      if (mine !== run.current) return;
      try {
        const got = await t212Status(key, secret, id);
        if (mine !== run.current) return;
        if (got.status === "ready" && got.content) {
          const name = got.filename ?? "trading212.csv";
          setSecret("");
          setKey("");
          setPhase({ kind: "idle" });
          onReady(name, fileOf(got.content));
          onToggle();
          return;
        }
        setPhase({ kind: "waiting" });
        poll(mine, id, EVERY_MS);
      } catch (error) {
        if (mine !== run.current) return;
        const why = failure(error);
        if (why.retry !== undefined) {
          setPhase({ kind: "slow", seconds: why.retry });
          poll(mine, id, why.retry * 1000);
          return;
        }
        setPhase({ kind: "error", why: why.why });
      }
    }, delay);
  };

  const ask = async (mine: number) => {
    try {
      const { report_id: id } = await t212Request(key.trim(), secret.trim());
      if (mine !== run.current) return;
      setPhase({ kind: "waiting" });
      poll(mine, id, FIRST_MS);
    } catch (error) {
      if (mine !== run.current) return;
      const why = failure(error);
      if (why.retry !== undefined) {
        setPhase({ kind: "slow", seconds: why.retry });
        timer.current = window.setTimeout(() => void ask(mine), why.retry * 1000);
        return;
      }
      setPhase({ kind: "error", why: why.why });
    }
  };

  const start = (event: FormEvent) => {
    event.preventDefault();
    stop();
    setPhase({ kind: "asking" });
    void ask(run.current);
  };

  const busy =
    phase.kind === "asking" || phase.kind === "waiting" || phase.kind === "slow";

  return (
    <>
      <Way
        aria-controls="im-t212-body"
        aria-expanded={open}
        icon="link"
        onClick={onToggle}
        sub={t("import.t212_sub")}
        title={t("import.t212_button")}
        trail="down"
      />
      <form className="im-t212" hidden={!open} id="im-t212-body" onSubmit={start}>
        <p className="im-fine">{t("import.t212_intro")}</p>
        <label className="im-label" htmlFor="im-t212-key">
          {t("import.t212_key")}
        </label>
        <input
          autoCapitalize="off"
          autoComplete="off"
          autoCorrect="off"
          className="im-input"
          disabled={busy}
          id="im-t212-key"
          name="t212-key"
          onChange={(event) => setKey(event.target.value)}
          spellCheck={false}
          type="text"
          value={key}
        />
        <label className="im-label" htmlFor="im-t212-secret">
          {t("import.t212_secret")}
        </label>
        <input
          autoCapitalize="off"
          autoComplete="off"
          autoCorrect="off"
          className="im-input"
          disabled={busy}
          id="im-t212-secret"
          name="t212-secret"
          onChange={(event) => setSecret(event.target.value)}
          spellCheck={false}
          type="password"
          value={secret}
        />
        <div className="im-t212-actions">
          <button
            className="im-btn im-btn-primary"
            disabled={busy || key.trim().length < 8 || secret.trim().length < 8}
            type="submit"
          >
            {t("import.t212_go")}
          </button>
          {busy && (
            <button
              className="im-btn im-btn-text"
              onClick={() => {
                stop();
                setPhase({ kind: "idle" });
              }}
              type="button"
            >
              {t("import.t212_cancel")}
            </button>
          )}
        </div>
        {phase.kind === "asking" && <Status label={t("import.t212_asking")} />}
        {phase.kind === "waiting" && <Status label={t("import.t212_waiting")} />}
        {phase.kind === "slow" && (
          <Status label={t("import.t212_slow", { seconds: phase.seconds })} />
        )}
        {phase.kind === "error" && (
          <p className="im-errors" role="alert">
            {phase.why === "bad" && t("import.t212_bad")}
            {phase.why === "perm" && t("import.t212_perm")}
            {phase.why === "invalid" && t("import.t212_invalid")}
            {phase.why === "unreachable" && t("import.t212_unreachable")}
            {(phase.why === "failed" || phase.why === "slow") &&
              t("import.t212_failed")}
          </p>
        )}
      </form>
    </>
  );
}
