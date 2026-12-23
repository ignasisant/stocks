// Which colour an origin wears and what each day's bar is made of. Pure.

export type Group = { key: string; label: string; color: string };

const UNTAGGED: Group = {
  key: "",
  label: "sin etiqueta",
  color: "var(--ag-series-other)",
};
const REST: Group = {
  key: "*",
  label: "otras etiquetas",
  color: "var(--ag-series-4)",
};

/**
 * Bottom to top. The tagged ones sit on the axis, where a handful of views can
 * be compared from day to day; the untagged bulk goes on top of them.
 */
export const GROUPS: Group[] = [
  { key: "instagram", label: "instagram", color: "var(--ag-series-1)" },
  { key: "tiktok", label: "tiktok", color: "var(--ag-series-2)" },
  { key: "share", label: "share", color: "var(--ag-series-3)" },
  REST,
  UNTAGGED,
];

/** The group of a tag: one per video (`tiktok-dia3`) counts as its network. */
export function groupOf(source: string): Group {
  if (!source) return UNTAGGED;
  return (
    GROUPS.find((g) => g.key && (source === g.key || source.startsWith(`${g.key}-`))) ??
    REST
  );
}

export type Slice = Group & { values: number[] };

/** The daily views of each group that has any, in stacking order. */
export function stack(bySource: Record<string, number[]>, days: number): Slice[] {
  return GROUPS.map((g) => {
    const values = Array.from({ length: days }, () => 0);
    for (const [source, views] of Object.entries(bySource))
      if (groupOf(source) === g)
        views.forEach((n, i) => (values[i] = (values[i] ?? 0) + n));
    return { ...g, values };
  }).filter((s) => s.values.some((n) => n > 0));
}
