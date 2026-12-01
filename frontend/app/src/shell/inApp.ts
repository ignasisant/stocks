/**
 * A link that stays in this app, or null.
 *
 * `startsWith("/")` is not that test: `//evil.example` and `/\evil.example`
 * both start with a slash and both leave for another host (a browser reads a
 * backslash as a slash, and drops a tab or a newline inside a URL). So the
 * URL is parsed against a stand-in origin and kept only if it is still on it;
 * what comes back is rebuilt from its parts, never the string as given.
 */
const HERE = "http://in.app";

export function inAppPath(url: string): string | null {
  if (!url.startsWith("/")) return null;
  let parsed: URL;
  try {
    parsed = new URL(url, HERE);
  } catch {
    return null;
  }
  if (parsed.origin !== HERE) return null;
  return parsed.pathname + parsed.search + parsed.hash;
}
