import { useMemo, useState } from "react";

import type { Snapshot, User } from "./api.ts";
import {
  age,
  ago,
  big,
  brokerName,
  countryName,
  day,
  daysSince,
  full,
  lastDays,
  num,
} from "./format.ts";
import { ReasonTag, Tag } from "./Tag.tsx";
import {
  cameBack,
  counts,
  FILTERS,
  handledAt,
  imported,
  mainDevice,
  neverImported,
  reasons,
  toCsv,
  visible,
  type Filter,
  type Sort,
  type SortKey,
} from "./users.ts";

type Props = {
  data: Snapshot;
  now: number;
  filter: Filter;
  onFilter: (filter: Filter) => void;
  openId: string | null;
  onOpen: (id: string) => void;
};

const COLUMNS: {
  key: SortKey | null;
  label: string;
  className?: string;
  num?: boolean;
}[] = [
  { key: "label", label: "Cuenta" },
  { key: null, label: "Perfil", className: "bo-col-profile" },
  { key: "last_active", label: "Último uso" },
  { key: "active_days_30", label: "Días activos" },
  { key: "chats", label: "Preguntas IA", num: true },
  { key: "tokens", label: "Tokens", num: true, className: "bo-col-tokens" },
  { key: null, label: "Valoraciones", className: "bo-col-thumbs" },
  { key: "positions", label: "Cartera" },
  { key: "first_seen", label: "Alta", className: "bo-col-signup" },
];

export function Users({ data, now, filter, onFilter, openId, onOpen }: Props) {
  const [query, setQuery] = useState("");
  const [sort, setSort] = useState<Sort>({ key: "last_active", desc: true });

  const rows = useMemo(
    () => visible(data.users, filter, query, sort, now),
    [data.users, filter, query, sort, now],
  );
  const tally = useMemo(() => counts(data.users, now), [data.users, now]);
  const days = useMemo(() => lastDays(data.today, data.days), [data.today, data.days]);

  const download = () => {
    const url = URL.createObjectURL(
      new Blob(["\uFEFF", toCsv(rows)], { type: "text/csv;charset=utf-8" }),
    );
    const a = document.createElement("a");
    a.href = url;
    a.download = `cuentas-${filter}-${data.today}.csv`;
    a.click();
    URL.revokeObjectURL(url);
  };

  const sortBy = (key: SortKey) =>
    setSort((s) =>
      s.key === key ? { key, desc: !s.desc } : { key, desc: key !== "label" },
    );

  return (
    <section className="bo-card bo-users" aria-labelledby="bo-users-title">
      <div className="bo-users-head">
        <h2 id="bo-users-title">Cuentas</h2>
        <div className="bo-segmented" role="group" aria-label="Filtrar cuentas">
          {FILTERS.map((f) => (
            <button
              key={f.id}
              type="button"
              title={f.hint}
              aria-pressed={filter === f.id}
              onClick={() => onFilter(f.id)}
            >
              {f.label} <span className="bo-count">{tally[f.id]}</span>
            </button>
          ))}
        </div>
        <input
          type="search"
          className="bo-search"
          placeholder="Buscar cuenta"
          aria-label="Buscar por e-mail, nombre, país, bróker, valor o nota"
          title="E-mail, nombre, país, bróker, valor en cartera o nota"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
        />
        <button
          type="button"
          className="bo-button bo-button-quiet"
          onClick={download}
          disabled={rows.length === 0}
          title="Descarga las cuentas de esta vista, con el filtro y la búsqueda aplicados"
        >
          CSV
        </button>
        <label className="bo-sort-by">
          <span className="bo-label">Ordenar por</span>
          <select
            value={sort.key}
            onChange={(e) => {
              const key = e.target.value as SortKey;
              setSort({ key, desc: key !== "label" });
            }}
          >
            {COLUMNS.map(
              (c) =>
                c.key && (
                  <option key={c.key} value={c.key}>
                    {c.label}
                  </option>
                ),
            )}
          </select>
        </label>
      </div>

      <div className="bo-table-wrap">
        <table className="bo-table">
          <thead>
            <tr>
              {COLUMNS.map((c) => (
                <th
                  key={c.label}
                  scope="col"
                  className={[c.className, c.num && "bo-num"].filter(Boolean).join(" ")}
                  aria-sort={
                    c.key && sort.key === c.key
                      ? sort.desc
                        ? "descending"
                        : "ascending"
                      : undefined
                  }
                >
                  {c.key ? (
                    <button type="button" onClick={() => sortBy(c.key!)}>
                      {c.label}
                      <span className="bo-sort" aria-hidden="true">
                        {sort.key === c.key ? (sort.desc ? "↓" : "↑") : ""}
                      </span>
                    </button>
                  ) : (
                    c.label
                  )}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {rows.map((u) => (
              <Row
                key={u.id}
                user={u}
                days={days}
                now={now}
                source={data.source}
                selected={u.id === openId}
                onOpen={() => onOpen(u.id)}
              />
            ))}
          </tbody>
        </table>
        {rows.length === 0 && (
          <p className="bo-empty-row">Ninguna cuenta con este filtro.</p>
        )}
      </div>
    </section>
  );
}

function Row({
  user: u,
  days,
  now,
  source,
  selected,
  onOpen,
}: {
  user: User;
  days: string[];
  now: number;
  source: Snapshot["source"];
  selected: boolean;
  onOpen: () => void;
}) {
  const active = new Set(u.active_days);
  const isNew = !u.estimated && daysSince(u.first_seen, now) <= 7;
  const quiet = daysSince(u.last_active, now);
  const why = reasons(u, now);
  return (
    <tr className={selected ? "bo-selected" : undefined} onClick={onOpen}>
      <td className="bo-account">
        <span className="bo-account-in">
          <button
            type="button"
            className="bo-link"
            title={
              u.guessed
                ? `${u.label}\nDeducido del nombre de su carpeta (${u.id})`
                : u.email || u.id
            }
            onClick={onOpen}
          >
            {u.label}
          </button>
          {u.id === "owner" && <Tag>tú</Tag>}
          {u.pseudonym && (
            <Tag
              tone="warn"
              title="Así la nombran los logs desde que prod seudonimiza las cuentas. Arranca el backoffice con AUTH_COOKIE_SECRET (la de prod) para unirla a su cuenta"
            >
              seudónimo
            </Tag>
          )}
          {u.test && (
            <Tag title="Cuenta de prueba o demo: no cuenta en los totales">prueba</Tag>
          )}
          {isNew && <Tag tone="up">nueva</Tag>}
          {u.gone && (
            <Tag
              tone="warn"
              title={
                source === "bucket"
                  ? "Sale en los logs pero ya no tiene carpeta en el bucket: cuenta borrada"
                  : "Sale en los logs pero no en la copia local de data/users"
              }
            >
              {source === "bucket" ? "borrada" : "no en la copia"}
            </Tag>
          )}
          {why.map((r) => (
            <ReasonTag key={r.id} reason={r} />
          ))}
          {handledAt(u) && (
            <Tag
              tone={cameBack(u) ? "up" : undefined}
              title={`Atendida ${full(handledAt(u))}${u.followup?.note ? `\n${u.followup.note}` : ""}`}
            >
              atendida {ago(handledAt(u), now)}
              {cameBack(u) && " · volvió"}
            </Tag>
          )}
        </span>
      </td>
      <td className="bo-col-profile">
        <Profile user={u} now={now} />
      </td>
      <td
        title={full(u.last_active)}
        className={quiet > 14 ? "bo-col-last bo-muted" : "bo-col-last"}
      >
        {ago(u.last_active, now)}
      </td>
      <td data-label="Días activos">
        <span className="bo-activity">
          <span className="bo-strip" aria-hidden="true">
            {days.map((d) => (
              <i key={d} className={active.has(d) ? "on" : undefined} />
            ))}
          </span>
          <span
            className="bo-num"
            aria-label={`${u.active_days_30} días activos en 30, ${u.active_days_7} en 7`}
          >
            {u.active_days_30}
            <span className="bo-faint"> · {u.active_days_7} en 7 d</span>
          </span>
        </span>
      </td>
      <td className="bo-num" data-label="Preguntas IA">
        {u.chats ? num(u.chats) : <Nil />}
      </td>
      <td className="bo-num bo-col-tokens">{u.tokens ? big(u.tokens) : <Nil />}</td>
      <td className="bo-col-thumbs">
        {u.thumbs_up || u.thumbs_down || u.feedback.length ? (
          <span className="bo-thumbs">
            <span aria-label={`${u.thumbs_up} útiles`}>👍 {u.thumbs_up}</span>
            <span aria-label={`${u.thumbs_down} no útiles`}>👎 {u.thumbs_down}</span>
            {u.feedback.length > 0 && (
              <span title="Mensajes de feedback">✉ {u.feedback.length}</span>
            )}
          </span>
        ) : (
          <Nil />
        )}
      </td>
      <td data-label="Cartera">
        {imported(u) ? (
          <span className="bo-stack">
            <span>
              {u.gone ? (
                <span className="bo-faint" title="Su libro no está en los datos leídos">
                  Importó
                </span>
              ) : (
                `${num(u.book.positions)} posiciones`
              )}
              {u.book.error && (
                <span className="bo-faint" title="El libro no se pudo leer entero">
                  {" "}
                  ?
                </span>
              )}
            </span>
            <span className="bo-faint">
              {[
                brokerName(u.import?.broker || u.imports.at(-1)?.broker),
                day(u.import?.at || u.imports.at(-1)?.ts, now),
              ]
                .filter((x) => x && x !== "—")
                .join(" · ")}
            </span>
          </span>
        ) : !neverImported(u) ? (
          <Nil />
        ) : (
          <span className={u.import_error ? "bo-down-text" : "bo-warn-text"}>
            {u.import_error ? "Error importación" : "Sin importar"}
          </span>
        )}
      </td>
      <td
        className="bo-col-signup"
        title={
          u.estimated
            ? "Estimada: la cuenta es anterior al registro de altas"
            : full(u.first_seen)
        }
      >
        {u.first_seen ? `${u.estimated ? "≈ " : ""}${day(u.first_seen, now)}` : <Nil />}
      </td>
    </tr>
  );
}

const Nil = () => <span className="bo-faint">—</span>;

/** Age and country over the device: what is known of the person, at a glance. */
function Profile({ user: u, now }: { user: User; now: number }) {
  const years = age(u.birth, now);
  const guess = u.country_from === "zone";
  const who = [
    years !== null && `${years} años`,
    u.country && `${guess ? "≈ " : ""}${countryName(u.country)}`,
  ].filter(Boolean);
  const device = mainDevice(u);
  const more = u.devices.length - 1;
  if (!who.length && !device) return <Nil />;
  return (
    <span className="bo-stack">
      <span title={guess ? "País deducido de su zona horaria" : undefined}>
        {who.length ? who.join(" · ") : <Nil />}
      </span>
      {device && (
        <span
          className="bo-faint"
          title={u.devices
            .map((d) => `${d.device || "Sin navegador conocido"} (${d.sessions})`)
            .join("\n")}
        >
          {device}
          {more > 0 && ` +${more}`}
          {u.push > 0 && <Tag title="Recibe notificaciones push">push</Tag>}
        </span>
      )}
    </span>
  );
}
