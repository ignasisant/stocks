/** The reader pressed the launcher to write, so the field takes the focus as
 *  soon as it exists: the panel and its composer load after the press, and
 *  the soft keyboard on a phone is what was asked for. Taken once. */
let wanted = false;

export function wantField(): void {
  wanted = true;
}

export function takeFieldWanted(): boolean {
  const was = wanted;
  wanted = false;
  return was;
}
