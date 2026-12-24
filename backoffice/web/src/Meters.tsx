import type { ReactNode } from "react";

import { num } from "./format.ts";

/** A ranked list with a bar per row, the first row's being the full width. */
export function Meters({
  rows,
}: {
  rows: { key: string; label: ReactNode; n: number; note?: string }[];
}) {
  const top = Math.max(1, ...rows.map((r) => r.n));
  return (
    <ul className="bo-meter-list bo-meters">
      {rows.map((r) => (
        <li key={r.key}>
          <span className="bo-clip">{r.label}</span>
          <span className="bo-meter" aria-hidden="true">
            <i style={{ width: `${(r.n / top) * 100}%` }} />
          </span>
          <span className="bo-num">
            {num(r.n)}
            {r.note && <span className="bo-faint"> · {r.note}</span>}
          </span>
        </li>
      ))}
    </ul>
  );
}
