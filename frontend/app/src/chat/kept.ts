/**
 * State that outlives the component drawing it, for as long as the tab does.
 *
 * The composer is taken down whenever the panel shows something else — the
 * list, the settings, nothing at all with the drawer shut — and its pictures,
 * documents and queued question went with it. A picture still being read when
 * that happens also has to land somewhere, so the value lives here and the
 * composer only follows it. The words themselves have their own draft
 * (`shell/draft.ts`), which survives a reload too; a file does not.
 */

import { useCallback, useSyncExternalStore } from "react";

type Cell = { value: unknown; followers: Set<() => void> };

const cells = new Map<string, Cell>();

function cell(key: string, first: () => unknown): Cell {
  let found = cells.get(key);
  if (!found) {
    found = { value: first(), followers: new Set() };
    cells.set(key, found);
  }
  return found;
}

/** `useState`, kept under `key` when the component goes. */
export function useKept<T>(
  key: string,
  first: () => T,
): [T, (next: T | ((was: T) => T)) => void] {
  const held = cell(key, first);
  const value = useSyncExternalStore(
    useCallback(
      (follow) => {
        held.followers.add(follow);
        return () => held.followers.delete(follow);
      },
      [held],
    ),
    () => held.value as T,
    first, // rendered to a string (tests): there is no tab to keep it for
  );
  const set = useCallback(
    (next: T | ((was: T) => T)) => {
      const was = held.value as T;
      const now = typeof next === "function" ? (next as (was: T) => T)(was) : next;
      if (Object.is(was, now)) return;
      held.value = now;
      for (const follow of held.followers) follow();
    },
    [held],
  );
  return [value, set];
}

/** `useRef`, kept under `key` when the component goes. */
export function useKeptRef<T>(key: string, first: () => T): { current: T } {
  return cell(`ref:${key}`, () => ({ current: first() })).value as { current: T };
}
