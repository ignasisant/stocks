import type { Snapshot } from "./api.ts";
import { Funnel } from "./Activation.tsx";
import { Bars } from "./Bars.tsx";
import { num } from "./format.ts";
import { Kpi } from "./Kpi.tsx";
import { metrics, plural } from "./metrics.ts";
import { Origins } from "./Origins.tsx";
import { Signups } from "./Signups.tsx";

/** From seeing the landing to having a book in: where people come from and stop. */
export function Acquisition({
  data,
  now,
  onOpen,
}: {
  data: Snapshot;
  now: number;
  onOpen: (id: string) => void;
}) {
  const m = metrics(data, now);
  return (
    <>
      <dl className="bo-kpis">
        <Kpi {...m.views} />
        <Kpi {...m.signups} />
        <Kpi {...m.conversion} />
      </dl>
      <div className="bo-pair">
        <Funnel funnel={data.funnel} days={data.days} />
        <Bars
          title="Altas por día"
          days={data.daily.map((d) => d.day)}
          values={data.daily.map((d) => d.signups)}
          color="var(--ag-series-2)"
          unit={(n) => plural(n, "alta", "altas")}
          total={`${num(data.totals.new_30d)} en ${data.days} d`}
        />
      </div>
      <Signups data={data} now={now} onOpen={onOpen} />
      <Origins origins={data.origins} visits={data.visits} days={data.days} />
    </>
  );
}
