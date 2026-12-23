import { useState, type PointerEvent } from "react";

import { day, num } from "./format.ts";
import type { Slice } from "./origins.ts";

const HEIGHT = 180;

const views = (n: number) => `${num(n)} ${n === 1 ? "vista" : "vistas"}`;

/** Landing views per day, each bar split by origin; pointing at one reads it. */
export function OriginStack({
  days,
  slices,
  total,
}: {
  days: string[];
  slices: Slice[];
  total: string;
}) {
  const [at, setAt] = useState<number | null>(null);
  const n = days.length;
  const totals = days.map((_, i) =>
    slices.reduce((sum, s) => sum + (s.values[i] ?? 0), 0),
  );
  const max = Math.max(1, ...totals);
  const peak = totals.indexOf(Math.max(...totals));
  const y = (v: number) => HEIGHT - (v / max) * (HEIGHT - 4);

  const point = (e: PointerEvent<SVGSVGElement>) => {
    const box = e.currentTarget.getBoundingClientRect();
    const i = Math.floor(((e.clientX - box.left) / box.width) * n);
    setAt(Math.min(n - 1, Math.max(0, i)));
  };

  return (
    <div>
      <div className="bo-bars-head">
        <span className="bo-label">Vistas de la landing por día y origen</span>
        <span className="bo-bars-value">{total}</span>
      </div>
      <div className="bo-stack">
        <svg
          viewBox={`0 0 ${n * 10} ${HEIGHT}`}
          preserveAspectRatio="none"
          role="img"
          aria-label={`Vistas de la landing por día y origen: máximo ${views(totals[peak] ?? 0)} el ${day(days[peak])}`}
          onPointerDown={point}
          onPointerMove={point}
          onPointerLeave={() => setAt(null)}
        >
          {days.map((d, i) => {
            let below = 0;
            return (
              <g key={d} opacity={at === null || at === i ? 1 : 0.45}>
                {slices.map((s) => {
                  const v = s.values[i] ?? 0;
                  if (!v) return null;
                  const bottom = y(below);
                  below += v;
                  const h = bottom - y(below);
                  // A hairline of card between slices, where there is room.
                  const gap = below > v && h > 3 ? 1 : 0;
                  return (
                    <rect
                      key={s.key}
                      x={i * 10 + 1.5}
                      width="7"
                      y={y(below)}
                      height={h - gap}
                      fill={s.color}
                    />
                  );
                })}
              </g>
            );
          })}
          <line
            x1="0"
            x2={n * 10}
            y1={HEIGHT - 0.5}
            y2={HEIGHT - 0.5}
            className="bo-axis"
          />
        </svg>
        {at === null ? null : (
          <div
            className="bo-stack-tip"
            style={
              at < n / 2
                ? { left: `calc(${((at + 1) / n) * 100}% + 6px)` }
                : { right: `calc(${((n - at) / n) * 100}% + 6px)` }
            }
          >
            <strong>
              {day(days[at])}: {views(totals[at] ?? 0)}
            </strong>
            {slices.map((s) =>
              s.values[at] ? (
                <span key={s.key}>
                  <span>
                    <i className="bo-swatch" style={{ background: s.color }} />
                    {s.label}
                  </span>
                  {num(s.values[at])}
                </span>
              ) : null,
            )}
          </div>
        )}
      </div>
      <div className="bo-bars-axis bo-faint" aria-hidden="true">
        <span>{day(days[0])}</span>
        <span>máx. {num(max)}</span>
        <span>{day(days[n - 1])}</span>
      </div>
    </div>
  );
}
