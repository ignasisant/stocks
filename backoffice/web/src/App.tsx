import { useCallback, useEffect, useRef, useState } from "react";

import {
  loadSnapshot,
  refreshStatus,
  startRefresh,
  type RefreshStatus,
  type Snapshot,
} from "./api.ts";
import { ago, day, full, num } from "./format.ts";
import { Overview } from "./Overview.tsx";
import { UserDetail } from "./UserDetail.tsx";
import { Users } from "./Users.tsx";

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

export function App() {
  const [data, setData] = useState<Snapshot | null>(null);
  const [loaded, setLoaded] = useState(false);
  const [error, setError] = useState("");
  const [refresh, setRefresh] = useState<RefreshStatus | null>(null);
  const [openId, setOpenId] = useState<string | null>(null);
  const poll = useRef<number | undefined>(undefined);
  const now = useNow(30_000);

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

  const running = refresh?.running ?? false;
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
          <>
            <Overview data={data} now={now} />
            <Users data={data} now={now} onOpen={setOpenId} openId={openId} />
          </>
        )}
      </main>

      {data && open && (
        <UserDetail
          key={open.id}
          user={open}
          data={data}
          now={now}
          onClose={() => setOpenId(null)}
        />
      )}
    </div>
  );
}

function Provenance({ data, now }: { data: Snapshot; now: number }) {
  const { logs } = data;
  return (
    <ul className="bo-provenance" aria-label="Origen de los datos">
      <li
        className={data.source === "bucket" ? "bo-chip" : "bo-chip bo-chip-warn"}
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
            ? "bo-chip"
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
