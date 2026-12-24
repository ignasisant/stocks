import { num } from "./format.ts";
import type { Delta, Metric } from "./metrics.ts";

/** One figure in a card of its own, with what it is and how it moved. */
export function Kpi({ label, value, sub, delta, bad }: Metric) {
  return (
    <div className={`bo-card bo-kpi${bad ? " bo-kpi-bad" : ""}`}>
      <dt className="bo-label">{label}</dt>
      <dd className="bo-kpi-value">{value}</dd>
      <dd className="bo-faint">{sub}</dd>
      {delta && <DeltaLine {...delta} />}
    </div>
  );
}

/** The same figure inside an area's card: how it moved, or else what it is. */
export function Figure({ label, value, sub, delta, bad }: Metric) {
  const moved = delta?.cur !== undefined && delta.prev !== undefined && !delta.what;
  return (
    <div className={bad ? "bo-figure bo-kpi-bad" : "bo-figure"} title={sub}>
      <dt className="bo-label">{label}</dt>
      <dd className="bo-kpi-value">{value}</dd>
      {moved && delta ? <DeltaLine {...delta} /> : <dd className="bo-faint">{sub}</dd>}
    </div>
  );
}

/** "▲ 3 · 30 d antes: 5": the same measure over the window before. */
function DeltaLine({ cur, prev, of, what, fmt = num }: Delta) {
  if (cur === undefined) return null;
  if (prev === undefined)
    return <dd className="bo-faint bo-delta">sin logs de {of}</dd>;
  const diff = cur - prev;
  const arrow = diff > 0 ? "▲" : diff < 0 ? "▼" : "=";
  const shown = diff === 0 ? "sin cambio" : `${arrow} ${fmt(Math.abs(diff))}`;
  const tone = diff > 0 ? "up" : diff < 0 ? "down" : "flat";
  return (
    <dd className={`bo-faint bo-delta bo-delta-${tone}`}>
      {shown} · {of}: {fmt(prev)}
      {what ? ` (${what})` : ""}
    </dd>
  );
}
