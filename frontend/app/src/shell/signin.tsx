/**
 * The way back to an account: the sign-in link and its button.
 *
 * The app itself is account-only; these are what a reader whose session
 * lapsed is offered, on the wall (`App.tsx`) or where a page's query is
 * refused (`Loaded` in `Layout.tsx`).
 */

import { useT } from "./i18n";
import { useSignIn } from "./session";
import { BASE, pagePath } from "./router";

/**
 * Where the round trip should come back to: this document's own path.
 *
 * Always this origin. The sign-in is a server route on the API's origin, which
 * in production is this one — but under `npm run dev` the document is served by
 * Vite under its asset base, and that path on the API's origin is a static-file
 * route that 404s. So the dev base is translated back to where the shell really
 * lives before it is handed over as `next`.
 *
 * `wall` names the prompt that was pressed, so the signup it leads to can say
 * which one converts (`auth.signup wall=`, `stocks logs funnel`). It defaults
 * to the page, and is named outright where the button belongs to the shell
 * rather than the page.
 */
export function signInHref(
  target: string | null,
  here?: Location,
  wall?: string,
): string | null {
  if (!target) return null;
  const { pathname, search } = here ?? window.location;
  const page = pagePath(pathname);
  const from = wall || page.split("/")[0] || "home";
  return (
    `${target}?next=${encodeURIComponent(`${BASE}/${page}${search}`)}` +
    `&wall=${encodeURIComponent(from)}`
  );
}

/**
 * The sign-in button, wherever one is offered.
 *
 * Renders nothing when the deployment has no identity provider configured — a
 * button that sends somebody to a route which 404s is worse than no button, and
 * `/me` tells us which deployment this is precisely so the shell need not guess.
 */
export function SignIn({
  label,
  className = "ag-btn",
  wall,
}: {
  label?: string;
  className?: string;
  /** Which prompt this is, where it is not the page's own (`signInHref`). */
  wall?: string;
}) {
  const t = useT();
  const href = signInHref(useSignIn(), undefined, wall);
  if (!href) return null;
  return (
    <a className={className} href={href}>
      {t(label ?? "common.sign_in_google")}
    </a>
  );
}
