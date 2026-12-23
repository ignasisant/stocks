/**
 * What the reader was notified of and has not opened.
 *
 * A pressed notification does not always arrive: an iPhone may launch the
 * Home Screen app on its start page, with neither the thread in the address
 * nor a word from the worker (`shell/push.ts`), and the reader is left on Home
 * looking for the message they pressed. So the app asks, each time it opens or
 * comes back to the front, what it last told them (`POST /visit`, which also
 * dates the visit), and the drawer takes it from there: the dot on the
 * assistant, the way in, and on an iPhone the thread itself (`offer`).
 */

import { useCallback, useEffect, useRef, useState } from "react";
import { send } from "./api";

/** `POST /visit` — `routes.visit.Unread`. */
export type Waiting = {
  id: string;
  title: string;
  /** The daily summary; an answer to the reader otherwise. */
  summary: boolean;
  /** Their question got no answer: it is there to be asked again. */
  failed?: boolean;
  /** When they were notified, epoch seconds. */
  at: number;
};

/** An app opened this soon after a notification was most likely opened by it. */
export const PRESSED_MS = 30 * 60_000;
/** Coming back twice within this asks once. */
const EVERY_MS = 10_000;
const KEY = "chatOffered";

const mark = (waiting: Waiting) => `${waiting.id}:${waiting.at}`;

/** Whether this device already offered it: once is a service, twice a nag. */
export function offered(waiting: Waiting): boolean {
  try {
    return window.localStorage.getItem(KEY) === mark(waiting);
  } catch {
    return false;
  }
}

export function markOffered(waiting: Waiting): void {
  try {
    window.localStorage.setItem(KEY, mark(waiting));
  } catch {
    // Storage off: it is offered again next time.
  }
}

/**
 * What to do about it on arriving: open the thread, say it is there, or
 * nothing. Opened by itself only where a press is known to get lost — the
 * iPhone's Home Screen app — soon after the notification, and never over a
 * drawer the reader already has open.
 */
export function offer(
  waiting: Waiting,
  now: number,
  { iosApp, open }: { iosApp: boolean; open: boolean },
): "open" | "say" {
  const soon = now - waiting.at * 1000 <= PRESSED_MS;
  return iosApp && soon && !open ? "open" : "say";
}

/** The thread waiting, given the one on screen (`reading`), which is read. */
export function useWaiting(reading: string | null): Waiting | null {
  const [waiting, setWaiting] = useState<Waiting | null>(null);
  const on = useRef(reading);
  on.current = reading;
  const asked = useRef(0);

  const ask = useCallback(() => {
    asked.current = Date.now();
    send<{ unread: Waiting | null }>(
      "POST",
      "/visit",
      { reading: on.current },
      { touches: [] },
    ).then(
      ({ unread }) => setWaiting(unread && unread.id !== on.current ? unread : null),
      () => undefined,
    );
  }, []);

  useEffect(() => {
    const back = () => {
      if (document.visibilityState !== "visible") return;
      if (Date.now() - asked.current >= EVERY_MS) ask();
    };
    back();
    document.addEventListener("visibilitychange", back);
    window.addEventListener("pageshow", back);
    return () => {
      document.removeEventListener("visibilitychange", back);
      window.removeEventListener("pageshow", back);
    };
  }, [ask]);

  // On screen now: read, and the server is told.
  useEffect(() => {
    if (waiting && reading === waiting.id) {
      setWaiting(null);
      ask();
    }
  }, [waiting, reading, ask]);

  return waiting;
}
