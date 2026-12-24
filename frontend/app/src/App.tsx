import { lazy, Suspense, useEffect, useRef } from "react";
import { Drawer } from "./chat/Drawer";
import { ApiError } from "./shell/api";
import { Bare } from "./shell/Bare";
import { Locked } from "./shell/Bring";
import { Broken, Crash } from "./shell/Crash";
import { browserLang, pinnedLang, Translations, useT } from "./shell/i18n";
import { onIdle } from "./shell/idle";
import { Layout, MAIN_ID, Skeleton } from "./shell/Layout";
import { BOTTOM, pageFor, preload } from "./shell/pages";
import { takeRestore, useRoute } from "./shell/router";
import { holdScroll } from "./shell/settle";
import { signInHref } from "./shell/signin";
import { useSession, WithSession } from "./shell/session";
import { LITE_BOTTOM, screenAt } from "./shell/start";
import { applyTheme, useThemeVersion } from "./shell/themeMode";

// The two screens of an account with no book yet: nobody else pays for them.
const Gate = lazy(() => import("./pages/import/Gate"));
const Lite = lazy(() => import("./pages/learn/Lite"));

/** Whether the reader asked for less data (`Save-Data`): then nothing is fetched ahead. */
function sparing(): boolean {
  const { connection } = navigator as Navigator & {
    connection?: { saveData?: boolean };
  };
  return connection?.saveData === true;
}

/**
 * The screen for a session that could not be fetched.
 *
 * Its own screen, not the sign-in one: telling a reader whose network dropped
 * to sign in is advice that cannot work and hides the real problem. This is
 * the only state in the app where there is nothing to render around — `/me`
 * and `/prefs` are what the chrome itself is built from.
 */
function Offline({ retry, error }: { retry: () => void; error?: unknown }) {
  const t = useT();
  // The one failure worth naming: the account's cloud copy could not be read,
  // so the API refused to serve an empty book whose next save would overwrite
  // it. The server says so with the catalog key for that outage; anything
  // else is the generic "data unavailable".
  const storage =
    error instanceof ApiError && error.detail === "common.storage_restore_failed";
  return (
    <div className="ag-wall">
      <h1>MyBrainStock</h1>
      <p>{t(storage ? "common.storage_restore_failed" : "common.data_unavailable")}</p>
      <button className="ag-btn" onClick={retry}>
        {t("common.retry")}
      </button>
    </div>
  );
}

/**
 * The wall, for a caller with no account: a session that lapsed while the
 * tab stayed open (the server sends a signed-out visitor to the landing
 * before this app loads), or the dev server. The sign-in comes back to the
 * page the reader was on. It sits outside the session, so the target comes
 * from `/me` rather than from `useSignIn()`; with none (`/me` itself refused),
 * the landing is the way in.
 */
function SignInWall({ signIn }: { signIn: string | null }) {
  const t = useT();
  return (
    <div className="ag-wall">
      <h1>MyBrainStock</h1>
      <p>{t("common.sign_in")}</p>
      <a className="ag-btn" href={signInHref(signIn) ?? "/"}>
        {t("common.cta_sign_in")}
      </a>
    </div>
  );
}

function Current() {
  const t = useT();
  const { page, params } = useRoute();
  const entry = pageFor(page);
  const { start } = useSession().prefs;
  const screen = screenAt(start, page, params);
  const Page =
    screen === "gate"
      ? Gate
      : screen === "lite"
        ? Lite
        : screen === "locked"
          ? Locked
          : entry.component;
  const label = screen === "gate" ? "import.rv_gate_title" : entry.label;

  // The document title is the shell's, not a page's: it is the one piece of
  // chrome a single-page app has to maintain by hand, and a link shared out of
  // here otherwise arrives as a bare "MyBrainStock" whichever screen it points at.
  // Localized, because the title bar is read in the reader's own language.
  useEffect(() => {
    document.title = `${t(label)} · MyBrainStock`;
  }, [t, label]);

  // The tab bar's pages and the chat panel, fetched once the shell is idle
  // after its first paint: the next tap then opens from the module cache
  // rather than the network. Hashed, immutable assets, so the fetch is paid
  // once per deploy. Not on a connection the reader asked to spare.
  useEffect(() => {
    // Nor the pages a new account cannot open yet.
    if (sparing() || start === "gate") return;
    return onIdle(() => {
      for (const slug of start === "lite" ? LITE_BOTTOM : BOTTOM) preload(slug);
      void import("./chat/Panel").catch(() => undefined);
    });
  }, [start]);

  // A move to another screen is announced to a screen reader by where focus
  // lands, and a keyboard reader would otherwise keep tabbing from a rail link
  // that no longer matches the page. Focus goes to the page column (not past
  // the first move: loading the app is not a navigation), and the scroll is
  // set here, once the page has rendered — the top after a push, where the
  // reader was after a back or forward step or on a screen they left minutes
  // ago (`router.KEEP_MS`) — held while the lazy page fills in, because it is
  // rarely tall enough on the first frame (`shell/settle`). Not at the
  // click: the page on screen stays until this one is ready, and would jump.
  const first = useRef(true);
  // The gate is one screen under every address, and moves its own focus.
  const focusKey = screen === "gate" ? "gate" : `${page}?${params.get("ticker") ?? ""}`;
  useEffect(() => {
    if (first.current) {
      first.current = false;
      return;
    }
    document.getElementById(MAIN_ID)?.focus({ preventScroll: true });
  }, [focusKey]);
  const scrollKey = `${page}?${params.toString()}`;
  useEffect(() => {
    const y = takeRestore();
    if (y === null) return;
    return holdScroll(window, y);
  }, [scrollKey]);

  // A page that throws while rendering keeps the chrome around it: the rail
  // and the search box still take the reader somewhere that works.
  return (
    <Crash
      resetKey={`${page}?${params.toString()}`}
      fallback={<Broken text={t("common.crash")} action={t("common.reload")} />}
    >
      <Suspense fallback={<Skeleton rows={6} />}>
        <Page />
      </Suspense>
    </Crash>
  );
}

/**
 * The account's theme, worn once the session names it. The inline script in
 * index.html already painted the copy this device kept; this corrects it when
 * the account was changed somewhere else.
 */
function ThemeFromAccount({ theme }: { theme: string | null | undefined }) {
  useEffect(() => applyTheme(theme), [theme]);
  return null;
}

export default function App() {
  // Charts read the colour tokens while rendering (`shell/theme.ts`): a theme
  // change renders the whole tree again so they repaint in the new set.
  useThemeVersion();
  const browser = browserLang(
    navigator.languages?.length ? navigator.languages : [navigator.language],
  );
  // A landing CTA's `?lang=` wins over the browser for anyone without a stored
  // preference — and on the wall and offline screens, which have none to read.
  const fallbackLang = pinnedLang(window.location.search) ?? browser;
  return (
    // The language is the account's preference, and the catalog cannot be
    // fetched until we know it — so the session resolves first and the
    // translations wrap only what is inside it.
    <WithSession
      pending={<Skeleton rows={6} />}
      wall={(signIn) => (
        <Translations lang={fallbackLang}>
          <SignInWall signIn={signIn} />
        </Translations>
      )}
      offline={(retry, error) => (
        <Translations lang={fallbackLang}>
          <Offline retry={retry} error={error} />
        </Translations>
      )}
    >
      {(session) => (
        <Translations lang={session.prefs.language ?? browser}>
          <ThemeFromAccount theme={session.prefs.theme} />
          {session.prefs.start === "gate" ? (
            <Bare drawer={<Drawer />}>
              <Current />
            </Bare>
          ) : (
            <Layout>
              <Current />
            </Layout>
          )}
        </Translations>
      )}
    </WithSession>
  );
}
