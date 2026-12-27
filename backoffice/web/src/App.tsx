import { useCallback, useEffect, useRef, useState } from "react";

import {
  loadSnapshot,
  markNote,
  markSeen,
  refreshStatus,
  saveFollowup,
  startRefresh,
  type NoteStatus,
  type RefreshStatus,
  type Snapshot,
} from "./api.ts";
import { ago, day, full, num } from "./format.ts";
import { Acquisition } from "./Acquisition.tsx";
import { Assistant } from "./Assistant.tsx";
import type { Follow } from "./FollowUp.tsx";
import { Health } from "./Health.tsx";
import { marked, openNotes } from "./notes.ts";
import type { Mark } from "./Opinions.tsx";
import { people } from "./metrics.ts";
import { Overview } from "./Overview.tsx";
import { href, parse, TABS, type Route } from "./route.ts";
import { Usage } from "./Usage.tsx";
import { UserDetail } from "./UserDetail.tsx";
import { Users } from "./Users.tsx";
import { counts } from "./users.ts";

const POLL_MS = 1000;
const RECHECK_MS = 5 * 60_000;

const STEPS: Record<string, string> = {
  accounts: "cuentas",
  logs: "logs",
  feedback: "feedback",
  visits: "visitas",
  health: "salud",
  fold: "cálculo",
};

/** Re-render every `ms` so "hace X" keeps moving while the page stays open. */
function useNow(ms: number): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const id = window.setInterval(() => setNow(Date.now()), ms);
    return () => window.clearInterval(id);
  }, [ms]);
  return now;
}

/** Where the address says we are; a new tab starts at its top. */
function useRoute(): Route {
  const [route, setRoute] = useState(() => parse(window.location.hash));
  useEffect(() => {
    const read = () => setRoute(parse(window.location.hash));
    window.addEventListener("hashchange", read);
    return () => window.removeEventListener("hashchange", read);
  }, []);
  const { tab } = route;
  useEffect(() => {
    window.scrollTo(0, 0);
    // On a phone the row of tabs scrolls: bring the open one into view.
    document
      .querySelector(".bo-tabs [aria-current]")
      ?.scrollIntoView({ block: "nearest", inline: "center" });
    const label = TABS.find((t) => t.id === tab)?.label;
    document.title = `${label} · Backoffice MyBrainStock`;
  }, [tab]);
  return route;
}

export function App() {
  const [data, setData] = useState<Snapshot | null>(null);
  const [loaded, setLoaded] = useState(false);
  const [error, setError] = useState("");
  const [refresh, setRefresh] = useState<RefreshStatus | null>(null);
  const poll = useRef<number | undefined>(undefined);
  const now = useNow(30_000);
  const route = useRoute();
  const openId = route.user;
  // Whether this page opened the panel, so closing it goes back a step instead
  // of leaving one behind.
  const pushed = useRef(false);
  const onOpen = (id: string) => {
    pushed.current = true;
    window.location.hash = href(route.tab, route.filter, id);
  };
  const onClose = () => {
    // Already gone: the back button closed it.
    if (!parse(window.location.hash).user) return;
    if (pushed.current) window.history.back();
    else window.location.replace(href(route.tab, route.filter));
    pushed.current = false;
  };

  const load = useCallback(async () => {
    try {
      setData(await loadSnapshot());
      setError("");
    } catch (e) {
      setError(String(e instanceof Error ? e.message : e));
    } finally {
      setLoaded(true);
    }
  }, []);

  const watch = useCallback(() => {
    window.clearTimeout(poll.current);
    const tick = async () => {
      try {
        const s = await refreshStatus();
        setRefresh(s);
        if (s.running) {
          poll.current = window.setTimeout(tick, POLL_MS);
          return;
        }
        if (s.error) setError(`No se pudo actualizar: ${s.error}`);
        await load();
      } catch (e) {
        setError(String(e instanceof Error ? e.message : e));
        setRefresh(null);
      }
    };
    void tick();
  }, [load]);

  useEffect(() => {
    // Reading the snapshot starts a refresh server-side when there is none
    // yet or it is over an hour old: follow it. Again while the page is open.
    const sync = async () => {
      await load();
      const s = await refreshStatus().catch(() => null);
      if (s?.running) watch();
    };
    void sync();
    const visible = () => {
      if (document.visibilityState === "visible") void sync();
    };
    const id = window.setInterval(visible, RECHECK_MS);
    document.addEventListener("visibilitychange", visible);
    return () => {
      window.clearTimeout(poll.current);
      window.clearInterval(id);
      document.removeEventListener("visibilitychange", visible);
    };
  }, [load, watch]);

  const onRefresh = async () => {
    setError("");
    try {
      setRefresh(await startRefresh());
      watch();
    } catch (e) {
      setError(String(e instanceof Error ? e.message : e));
    }
  };

  // Shown at once, and put back if the server did not take it.
  const onMark: Mark = async (note, status) => {
    const { id, status: before } = note;
    if (!id || !before || before === status) return;
    const show = (next: NoteStatus) =>
      setData((d) => (d ? { ...d, users: marked(d.users, id, next) } : d));
    setError("");
    show(status);
    try {
      await markNote(id, status);
    } catch (e) {
      show(before);
      setError(`No se pudo marcar: ${e instanceof Error ? e.message : String(e)}`);
    }
  };

  const onFollow: Follow = async (id, change) => {
    const followup = await saveFollowup(id, change);
    setData((d) =>
      d
        ? { ...d, users: d.users.map((u) => (u.id === id ? { ...u, followup } : u)) }
        : d,
    );
  };

  const onHandled = (id: string) => {
    setError("");
    onFollow(id, { handled: true }).catch((e) =>
      setError(`No se pudo marcar: ${e instanceof Error ? e.message : String(e)}`),
    );
  };

  // Up to what this page shows, not up to now: what the logs bring next is new.
  const onSeen = async () => {
    if (!data) return;
    const at = data.generated_at;
    setError("");
    try {
      await markSeen(at);
      setData((d) => (d ? { ...d, seen: at } : d));
    } catch (e) {
      setError(`No se pudo marcar: ${e instanceof Error ? e.message : String(e)}`);
    }
  };

  const running = refresh?.running ?? false;
  const waiting = data ? counts(data.users, now).attention : 0;
  const unresolved = data ? openNotes(people(data.users)) : 0;
  const open = data?.users.find((u) => u.id === openId) ?? null;

  return (
    <div className="bo-shell">
      <header className="bo-top">
        <div className="bo-brand">
          <h1>Backoffice</h1>
          <span className="bo-faint">MyBrainStock · solo en este equipo</span>
        </div>
        {data && <Provenance data={data} now={now} />}
        <button
          type="button"
          className="bo-button"
          onClick={onRefresh}
          disabled={running}
          aria-live="polite"
        >
          {running
            ? `Actualizando ${STEPS[refresh?.step ?? ""] ?? ""}… ${Math.round(refresh?.elapsed ?? 0)} s`
            : "Actualizar"}
        </button>
      </header>
      <nav className="bo-nav" aria-label="Secciones">
        <div className="bo-tabs">
          {TABS.map((t) => (
            <a
              key={t.id}
              href={href(t.id)}
              aria-current={route.tab === t.id ? "page" : undefined}
            >
              {t.label}
              {t.id === "cuentas" && waiting > 0 && (
                <span
                  className="bo-badge"
                  title={`${waiting} requieren atención`}
                  aria-label={`${waiting} requieren atención`}
                >
                  {waiting}
                </span>
              )}
              {t.id === "ia" && unresolved > 0 && (
                <span
                  className="bo-badge"
                  title={`${unresolved} mensajes sin resolver`}
                  aria-label={`${unresolved} mensajes sin resolver`}
                >
                  {unresolved}
                </span>
              )}
            </a>
          ))}
        </div>
      </nav>

      {error && (
        <p className="bo-banner bo-banner-critical" role="alert">
          {error}
        </p>
      )}

      <main className="bo-main">
        {!loaded ? (
          <Skeleton />
        ) : !data ? (
          <section className="bo-empty">
            <h2>Preparando la primera foto</h2>
            <p>
              Leyendo las cuentas y 30 días de logs de producción. La primera vez tarda
              alrededor de un minuto; después se abre al instante.
            </p>
            {!running && (
              <button type="button" className="bo-button" onClick={onRefresh}>
                Empezar
              </button>
            )}
          </section>
        ) : (
          <Tab
            route={route}
            data={data}
            now={now}
            openId={openId}
            onOpen={onOpen}
            onMark={onMark}
            onHandled={onHandled}
            onSeen={onSeen}
          />
        )}
      </main>

      {data && open && (
        <UserDetail
          key={open.id}
          user={open}
          data={data}
          now={now}
          onClose={onClose}
          onMark={onMark}
          onFollow={onFollow}
        />
      )}
    </div>
  );
}

function Tab({
  route,
  data,
  now,
  openId,
  onOpen,
  onMark,
  onHandled,
  onSeen,
}: {
  route: Route;
  data: Snapshot;
  now: number;
  openId: string | null;
  onOpen: (id: string) => void;
  onMark: Mark;
  onHandled: (id: string) => void;
  onSeen: () => void;
}) {
  switch (route.tab) {
    case "resumen":
      return (
        <Overview
          data={data}
          now={now}
          onOpen={onOpen}
          onHandled={onHandled}
          onSeen={onSeen}
        />
      );
    case "cuentas":
      return (
        <Users
          data={data}
          now={now}
          filter={route.filter}
          onFilter={(f) => window.location.replace(href("cuentas", f))}
          openId={openId}
          onOpen={onOpen}
        />
      );
    case "uso":
      return <Usage data={data} now={now} />;
    case "captacion":
      return <Acquisition data={data} now={now} onOpen={onOpen} />;
    case "ia":
      return <Assistant data={data} now={now} onOpen={onOpen} onMark={onMark} />;
    case "salud":
      return data.health ? (
        <Health
          health={data.health}
          days={data.days}
          users={data.users}
          now={now}
          onOpen={onOpen}
        />
      ) : (
        <p className="bo-faint">Aún sin datos de salud: actualiza.</p>
      );
  }
}

function Provenance({ data, now }: { data: Snapshot; now: number }) {
  const { logs } = data;
  return (
    <ul className="bo-provenance" aria-label="Origen de los datos">
      <li
        className={
          data.source === "bucket" ? "bo-chip bo-chip-ok" : "bo-chip bo-chip-warn"
        }
        title={
          data.source === "bucket"
            ? "Cuentas leídas del bucket R2 de producción (solo lectura)"
            : "Sin claves [storage] en este equipo: las cuentas son las de data/users de este checkout, no las de producción"
        }
      >
        {data.source === "bucket" ? "Cuentas: producción" : "Cuentas: copia local"}
      </li>
      <li
        className={
          logs.status === "ok"
            ? "bo-chip bo-chip-ok"
            : logs.status === "truncated"
              ? "bo-chip bo-chip-warn"
              : "bo-chip bo-chip-critical"
        }
        title={logs.error || `${num(logs.lines)} líneas de Cloud Logging`}
      >
        {logs.status === "ok"
          ? `Logs desde ${day(logs.oldest, now)}`
          : logs.status === "truncated"
            ? `Logs incompletos antes de ${day(logs.oldest, now)}`
            : "Sin logs"}
      </li>
      {data.totals.pseudonyms > 0 && (
        <li
          className="bo-chip bo-chip-warn"
          title={
            data.unmasked
              ? "Seudónimos de los logs que ninguna cuenta conocida produce: cuentas nuevas que no están en las carpetas leídas"
              : "Prod nombra las cuentas de sus logs con un seudónimo (u_…). Sin AUTH_COOKIE_SECRET aquí no se pueden unir a su cuenta: su actividad cuenta, pero una persona puede salir dos veces en activas"
          }
        >
          {data.totals.pseudonyms} seudónimo{data.totals.pseudonyms === 1 ? "" : "s"}{" "}
          sin resolver
        </li>
      )}
      {data.feedback_error && (
        <li className="bo-chip bo-chip-warn" title={data.feedback_error}>
          Sin valoraciones
        </li>
      )}
      <li className="bo-faint" title={full(data.generated_at)}>
        Actualizado {ago(data.generated_at, now)}
      </li>
    </ul>
  );
}

function Skeleton() {
  return (
    <div className="bo-skeleton" aria-busy="true" aria-label="Cargando">
      <div className="bo-skel bo-skel-row" />
      <div className="bo-skel bo-skel-chart" />
      <div className="bo-skel bo-skel-table" />
    </div>
  );
}
