// How far each signup got: the first-run wizard, then a book in. Pure.

import type { User, Wizard } from "./api.ts";
import { imported, typedIn } from "./users.ts";

/** The wizard's screens in the order they are met, as the page names them. */
export const SCREENS: Record<string, string> = {
  lang: "Idioma",
  you: "Nombre y nacimiento",
  residence: "Dónde tributa",
  source: "Cómo nos conoció",
  ai: "Si usa una IA",
  which: "Qué IA usa",
  memo: "Resumen de su IA",
  review: "Revisar el resumen",
  connect: "Conectar su IA",
  risk: "Pérdida que aguanta",
  horizon: "Plazo",
  knowledge: "Cuánto sabe",
  focus: "Qué sigue",
  constraints: "Reglas",
  notes: "Notas",
};

const screen = (id: string) => SCREENS[id] ?? (id || "el principio");

export type Outcome = { text: string; tone: "ok" | "warn" | "down" | "none" };

export function wizardOutcome(w: Wizard | null): Outcome {
  if (!w) return { text: "Sin registro", tone: "none" };
  if (w.state === "left") return { text: `Lo dejó en «${screen(w.at)}»`, tone: "warn" };
  if (w.state === "skipped")
    return { text: `Lo saltó en «${screen(w.at)}»`, tone: "warn" };
  const n = w.skipped.length;
  return {
    text: n ? `Terminado, ${n} sin responder` : "Terminado",
    tone: "ok",
  };
}

/** The furthest step towards a book in; a visit to Importar is the logs' word. */
export function bookOutcome(u: User): Outcome {
  if (typedIn(u)) return { text: "Escribió sus posiciones", tone: "ok" };
  if (imported(u)) return { text: "Importó", tone: "ok" };
  if (u.uploads > 0) return { text: "Subió un archivo y no importó", tone: "down" };
  if (u.entry.includes("type"))
    return { text: "Empezó a escribir posiciones y no guardó", tone: "warn" };
  if (u.entry.includes("later"))
    return { text: "No tenía el extracto a mano", tone: "warn" };
  if (u.entry.includes("look"))
    return { text: "Quiso mirar antes de importar", tone: "none" };
  if (u.entry.includes("lite"))
    return { text: "Dijo que aún no invierte", tone: "none" };
  if (u.entry.includes("gate"))
    return { text: "Vio «Trae tu cartera» y no siguió", tone: "warn" };
  if (u.pages["/import"])
    return { text: "Abrió Importar y no subió nada", tone: "warn" };
  return { text: "No abrió Importar", tone: "warn" };
}

/** Per screen, of those shown it: who passed it over and who stopped there. */
export function screens(
  users: User[],
): { id: string; label: string; shown: number; skipped: number; left: number }[] {
  const seen = users.flatMap((u) => (u.wizard ? [u.wizard] : []));
  return Object.entries(SCREENS)
    .map(([id, label]) => ({
      id,
      label,
      shown: seen.filter((w) => w.shown.includes(id)).length,
      skipped: seen.filter((w) => w.skipped.includes(id)).length,
      left: seen.filter((w) => w.state !== "done" && w.at === id).length,
    }))
    .filter((r) => r.shown > 0);
}
