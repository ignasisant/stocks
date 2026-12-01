/**
 * How much of the account is set up, read off `GET /onboarding`'s `setup`
 * map. Shared by Aprender's tour card and Ajustes' header, which both say it.
 */

/** Capabilities on, and of how many — null when there is nothing to count. */
export function progress(setup: Record<string, boolean>): [number, number] | null {
  const states = Object.values(setup);
  if (!states.length) return null;
  return [states.filter(Boolean).length, states.length];
}
