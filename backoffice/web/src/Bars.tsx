import { useState, type PointerEvent } from "react";

import { day, num } from "./format.ts";

type Props = {
  title: string;
  days: string[];
  values: number[];
  /** CSS colour of the bars, a DS token. */
  color: string;
  /** "3 activos" for one day's caption. */
  unit: (n: number) => string;
  /** The headline beside the title when no bar is pointed at. */
  total: string;
  format?: (n: number) => string;
  /** "—" instead of bars: the numbers are unknown, not zero. */
  unknown?: boolean;
  /** Inside a card already: no card of its own. */
  bare?: boolean;
};

/** One value per day as bars; pointing at a bar names its day and value. */
export function Bars({
  title,
  days,
  values,
  color,
  unit,
  total,
  format = num,
  unknown,
  bare,
}: Props) {
  const [at, setAt] = useState<number | null>(null);
  const max = Math.max(1, ...values);
  const n = values.length;

  const point = (e: PointerEvent<SVGSVGElement>) => {
    const box = e.currentTarget.getBoundingClientRect();
    const i = Math.floor(((e.clientX - box.left) / box.width) * n);
    setAt(Math.min(n - 1, Math.max(0, i)));
  };

  const caption = at === null ? total : `${day(days[at])}: ${unit(values[at] ?? 0)}`;
  const peak = values.reduce((best, v, i) => (v > (values[best] ?? 0) ? i : best), 0);

  return (
    <figure className={bare ? "bo-bars bo-bars-bare" : "bo-card bo-bars"}>
      <figcaption className="bo-bars-head">
        <span className="bo-label">{title}</span>
        <span className="bo-bars-value" aria-live="polite">
          {unknown ? "—" : caption}
        </span>
      </figcaption>
      {unknown ? (
        <p className="bo-faint bo-bars-unknown">Sin logs: no se puede contar.</p>
      ) : (
        <svg
          viewBox={`0 0 ${n * 10} 100`}
          preserveAspectRatio="none"
          role="img"
          aria-label={`${title}: máximo ${unit(values[peak] ?? 0)} el ${day(days[peak])}`}
          onPointerMove={point}
          onPointerLeave={() => setAt(null)}
        >
          <line x1="0" x2={n * 10} y1="99.5" y2="99.5" className="bo-axis" />
          {values.map((v, i) => {
            const h = v === 0 ? 0 : Math.max(2, (v / max) * 96);
            return (
              <rect
                key={days[i]}
                x={i * 10 + 1.5}
                width="7"
                y={100 - h}
                height={h}
                rx="1"
                fill={color}
                opacity={at === null || at === i ? 1 : 0.45}
              />
            );
          })}
        </svg>
      )}
      <div className="bo-bars-axis bo-faint" aria-hidden="true">
        <span>{day(days[0])}</span>
        <span>máx. {format(max)}</span>
        <span>{day(days[n - 1])}</span>
      </div>
    </figure>
  );
}
