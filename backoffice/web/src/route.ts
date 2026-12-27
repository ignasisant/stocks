// The page's address: "#cuentas/attention?u=ana_x_com" is a tab, in Cuentas its
// filter, and the account whose panel is open, so each can be reloaded, linked
// and left with the back button.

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

export type Route = { tab: TabId; filter: Filter; user: string | null };

/** Anything unknown is the summary, with every account. */
export function parse(hash: string): Route {
  const [path = "", query] = hash.replace(/^#/, "").split("?");
  const [tab, filter] = path.split("/");
  return {
    tab: TABS.find((t) => t.id === tab)?.id ?? "resumen",
    filter: FILTERS.find((f) => f.id === filter)?.id ?? "all",
    user: new URLSearchParams(query).get("u") || null,
  };
}

export const href = (
  tab: TabId,
  filter: Filter = "all",
  user: string | null = null,
): string =>
  (filter === "all" ? `#${tab}` : `#${tab}/${filter}`) +
  (user ? `?${new URLSearchParams({ u: user })}` : "");
