/**
 * The ticking line that says something the reader asked for is being done.
 *
 * Everything a press waits on draws one — an answer, a statement being read
 * or written, a voice note being transcribed, a ledger being wiped. A control
 * that only goes disabled tells the reader nothing: it looks broken, and on a
 * phone the disabled state barely reads at all.
 *
 * A status rather than a plain line: it is the only thing that tells a screen
 * reader the press was taken, and it is announced now rather than held back
 * with whatever it is waiting on.
 *
 * `patient` is for waits that can run past a minute (a model reading a long
 * file): after `SLOW_S` seconds a second line counts the time and says it is
 * still going, because a glyph pulsing for a minute reads as a hang.
 */

import { useEffect, useState } from "react";

import { useT } from "../shell/i18n";
import "./ui.css";

/** Seconds of silence before a patient line owns up to taking a while. */
export const SLOW_S = 8;

function useElapsed(on: boolean): number {
  const [seconds, setSeconds] = useState(0);
  useEffect(() => {
    if (!on) return;
    const started = Date.now();
    const timer = window.setInterval(
      () => setSeconds(Math.floor((Date.now() - started) / 1000)),
      1000,
    );
    return () => window.clearInterval(timer);
  }, [on]);
  return seconds;
}

export function Status({
  label,
  patient = false,
}: {
  label: string;
  patient?: boolean;
}) {
  const t = useT();
  const seconds = useElapsed(patient);
  return (
    <div className="ag-work" role="status">
      <span className="ag-work-glyph" aria-hidden="true">
        ✻
      </span>
      <span className="ag-work-text">
        {label}
        {patient && seconds >= SLOW_S && (
          <span className="ag-work-slow">{t("common.still_working", { seconds })}</span>
        )}
      </span>
    </div>
  );
}
