/**
 * The `ref` of a question that opens where its button was, at the end of a
 * scrolling screen: brought into view with its answers. Taller than the
 * button it replaces, on a phone it opened with "Delete" and "Cancel" under
 * the edge. Module-level, so it runs once, as the question appears.
 */
export function inView(el: HTMLElement | null): void {
  el?.scrollIntoView?.({ block: "nearest" });
}
