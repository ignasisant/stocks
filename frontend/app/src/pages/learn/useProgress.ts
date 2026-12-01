/**
 * Which lessons this reader has read, and the press that changes it.
 *
 * A signed-in reader's list lives in their prefs (`POST /learn/progress`); the
 * server's answer replaces the optimistic tick, so two tabs settle on the same
 * list.
 */

import { useCallback, useEffect, useMemo, useState } from "react";

import { send } from "../../shell/api";
import { toggled } from "./logic";

export type Progress = {
  /** Null until the curriculum has said, for a signed-in reader. */
  done: ReadonlySet<string> | null;
  mark: (lesson: string, on: boolean) => void;
};

export function useProgress(server: readonly string[] | null): Progress {
  const [done, setDone] = useState<readonly string[] | null>(server);

  useEffect(() => {
    setDone(server);
  }, [server]);

  const mark = useCallback(
    (lesson: string, on: boolean) => {
      const before = done ?? [];
      const next = toggled(before, lesson, on);
      setDone(next);
      send<{ done: string[] }>(
        "POST",
        "/learn/progress",
        { lesson, done: on },
        { touches: ["/learn"] },
      ).then(
        (out) => setDone(out.done),
        // Put the tick back: a mark that did not save should not look saved.
        () => setDone(before),
      );
    },
    [done],
  );

  const set = useMemo(() => (done ? new Set(done) : null), [done]);
  return { done: set, mark };
}
