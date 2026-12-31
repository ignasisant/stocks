/**
 * The wait for a preview, as the steps it is made of.
 *
 * One request reads the whole file, and it can take from a second to half a
 * minute. Every step is on screen from the start, so nothing moves as they are
 * ticked, and what the file turned out to hold is said as soon as it is known.
 *
 * A plain `fetch`, like the corner banner's poll (`shell/progress`): it is not
 * something the reader waits on. When it fails the clock carries on alone.
 */

import { useEffect, useState } from "react";
import { useT } from "../../shell/i18n";
import { POLL_MS } from "../../shell/poll";
import type { ImportProgress } from "../../api.gen";
import { Glyph } from "./Glyph";
import { BEFORE, STEPS, reached, shareOf } from "./readSteps";
import type { ReadStep, Reading as At } from "./readSteps";
import { useVocabulary } from "./text";
import "./reading.css";

/** Past this the page owns up to taking longer than it said. */
const LONG_S = 30;

function useReading(): { at: At; seconds: number } {
  const [answer, setAnswer] = useState<{ at: At; heard: number }>(() => ({
    at: BEFORE,
    heard: Date.now(),
  }));
  const [now, setNow] = useState(() => Date.now());
  const [started] = useState(now);
  useEffect(() => {
    const clock = window.setInterval(() => setNow(Date.now()), 500);
    const scope = new AbortController();
    let timer: number | undefined;
    const poll = () => {
      fetch("/api/v1/import/progress", {
        credentials: "same-origin",
        signal: scope.signal,
      })
        .then((response) => (response.ok ? response.json() : Promise.reject(response)))
        .then((body: ImportProgress) => {
          const { step } = body;
          // Null is before the server has the file, or after it has answered:
          // what is on screen stands either way.
          if (step)
            setAnswer((prior) =>
              reached(step, prior.at.step) < 0
                ? prior
                : {
                    at: {
                      step,
                      done: body.done ?? 0,
                      total: body.total ?? 0,
                      spent: body.step_elapsed_s ?? 0,
                      expected: body.expected_s ?? null,
                      rows: body.rows ?? 0,
                      source: body.source ?? "",
                    },
                    heard: Date.now(),
                  },
            );
          timer = window.setTimeout(poll, POLL_MS.reading);
        })
        .catch(() => undefined);
    };
    timer = window.setTimeout(poll, POLL_MS.reading / 2);
    return () => {
      window.clearInterval(clock);
      window.clearTimeout(timer);
      scope.abort();
    };
  }, []);
  const since = Math.max(0, (now - answer.heard) / 1000);
  return {
    at: { ...answer.at, spent: answer.at.spent + since },
    seconds: Math.floor((now - started) / 1000),
  };
}

export function Reading({ filename }: { filename?: string }) {
  const { at, seconds } = useReading();
  return <ReadingSteps at={at} filename={filename} seconds={seconds} />;
}

/** With a `filename` it is the chat's: named, and a line per step. */
export function ReadingSteps({
  at,
  filename,
  seconds,
}: {
  at: At;
  filename?: string;
  seconds: number;
}) {
  const t = useT();
  const vocab = useVocabulary();
  const share = Math.round(shareOf(at) * 100);

  const said = (step: ReadStep): string => {
    if (step === "read" && at.rows > 0)
      return [vocab.tn("import.read_found", at.rows), at.source]
        .filter(Boolean)
        .join(" · ");
    if (step !== at.step) return "";
    if (step === "check") return filename ? "" : t("import.read_check_note");
    if (step === "companies" && at.total > 0)
      return t("import.read_of", {
        done: vocab.num(at.done, 0),
        total: vocab.num(at.total, 0),
      });
    return "";
  };

  const foot =
    seconds >= LONG_S
      ? "import.read_long"
      : filename && at.step === "check"
        ? "import.read_check_note"
        : "import.read_nothing_saved";

  return (
    <div className={filename ? "ims-reading ims-reading-tight" : "ims-reading"}>
      {filename && (
        <p className="ims-reading-title">{t("chat.work_reading", { filename })}</p>
      )}
      <div
        aria-label={t("import.rv_reading")}
        aria-valuemax={100}
        aria-valuemin={0}
        aria-valuenow={share}
        className="ims-reading-bar"
        role="progressbar"
      >
        <span style={{ transform: `scaleX(${share / 100})` }} />
      </div>
      <ol className="ims-reading-steps">
        {STEPS.map((step) => {
          const to = reached(step, at.step);
          const state = to < 0 ? "done" : to === 0 ? "on" : "next";
          return (
            <li
              aria-current={state === "on" ? "step" : undefined}
              className={`ims-reading-${state}`}
              key={step}
            >
              <span aria-hidden="true" className="ims-reading-dot">
                {state === "done" && <Glyph name="check" />}
              </span>
              <span className="ims-reading-name">{t(`import.read_${step}`)}</span>
              <span className="ims-reading-said">{said(step)}</span>
            </li>
          );
        })}
      </ol>
      <p className="ag-sr" role="status">
        {t(`import.read_${at.step}`)}
      </p>
      <p className="ims-reading-foot">{t(foot)}</p>
    </div>
  );
}
