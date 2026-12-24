// The page's address: "#cuentas/attention" is a tab and, in Cuentas, its
// filter, so a tab can be reloaded, linked and left with the back button.

import { FILTERS, type Filter } from "./users.ts";

export const TABS = [
  { id: "resumen", label: "Resumen" },
  { id: "cuentas", label: "Cuentas" },
  { id: "uso", label: "Uso" },
  { id: "captacion", label: "Captación" },
  { id: "ia", label: "IA y opiniones" },
  { id: "salud", label: "Salud" },
] as const;

export type TabId = (typeof TABS)[number]["id"];

export type Route = { tab: TabId; filter: Filter };

/** Anything unknown is the summary, with every account. */
export function parse(hash: string): Route {
  const [tab, filter] = hash.replace(/^#/, "").split("/");
  return {
    tab: TABS.find((t) => t.id === tab)?.id ?? "resumen",
    filter: FILTERS.find((f) => f.id === filter)?.id ?? "all",
  };
}

export const href = (tab: TabId, filter: Filter = "all"): string =>
  filter === "all" ? `#${tab}` : `#${tab}/${filter}`;
