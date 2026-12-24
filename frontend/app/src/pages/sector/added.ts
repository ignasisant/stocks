/**
 * The companies a reader ranks with each sector's cohort, kept on this device:
 * a bank added on Monday is still in Financial Services on Friday. Checked on
 * the way back in against the shape the server accepts, since one bad symbol
 * would refuse the whole page.
 */

import { useCallback, useState } from "react";
import { MAX_ADDED, SYMBOL } from "../review/format";

const KEY = "ag.sector.added";

type Added = Record<string, string[]>;

export function readAdded(raw: string | null): Added {
  try {
    const kept: unknown = JSON.parse(raw ?? "{}");
    if (typeof kept !== "object" || kept === null || Array.isArray(kept)) return {};
    return Object.fromEntries(
      Object.entries(kept)
        .filter((entry): entry is [string, unknown[]] => Array.isArray(entry[1]))
        .map(([sector, names]) => [
          sector,
          names
            .filter((one): one is string => typeof one === "string" && SYMBOL.test(one))
            .slice(0, MAX_ADDED),
        ]),
    );
  } catch {
    return {};
  }
}

function load(): Added {
  try {
    return readAdded(localStorage.getItem(KEY));
  } catch {
    return {};
  }
}

const NONE: string[] = [];

export function useAdded(sector: string): [string[], (next: string[]) => void] {
  const [all, setAll] = useState<Added>(load);
  const set = useCallback(
    (next: string[]) => {
      setAll((current) => {
        const kept = { ...current, [sector]: next };
        try {
          localStorage.setItem(KEY, JSON.stringify(kept));
        } catch {
          /* private window, blocked storage: kept until the page is left */
        }
        return kept;
      });
    },
    [sector],
  );
  return [all[sector] ?? NONE, set];
}
