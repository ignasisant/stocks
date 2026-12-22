/**
 * The session decisions that are worth testing without a DOM.
 *
 * There is no jsdom in this project, on purpose — a shell test that needs a
 * browser is usually a test of React rather than of this app. So the two
 * decisions that would actually hurt if they were wrong are pure functions,
 * and this is them: which screen a session query means, and where a sign-in
 * comes back to.
 */

import { describe, expect, it } from "vitest";
import { screenFor, sessionFrom, type Me, type Prefs } from "./session";
import { signInHref } from "./signin";

const PREFS = { currency: "EUR", language: null } as unknown as Prefs;

describe("screenFor", () => {
  it("gives every query state a screen of its own", () => {
    expect(screenFor("loading")).toBe("pending");
    expect(screenFor("loaded")).toBe("app");
    expect(screenFor("signed-out")).toBe("wall");
    expect(screenFor("failed")).toBe("offline");
  });

  it("does not send a reader whose network dropped to a login page", () => {
    // The branch this file exists for. `failed` and `signed-out` used to
    // render the same fallback, which was harmless while signed-out was the
    // ordinary state — and became advice that cannot work the moment the
    // ordinary state was "guest".
    expect(screenFor("failed")).not.toBe(screenFor("signed-out"));
  });

  it("walls off a caller /me names as no account", () => {
    // The app is account-only: a lapsed cookie (or the dev server) answers
    // "guest", and that caller is sent to sign in rather than shown the app.
    expect(screenFor("loaded", { kind: "guest", sign_in: "/auth/login" })).toBe("wall");
    expect(screenFor("loaded", { kind: "session", email: "a@example.com" })).toBe(
      "app",
    );
    expect(screenFor("loaded", { kind: "token" })).toBe("app");
  });
});

describe("sessionFrom", () => {
  it("keeps the address of somebody signed in", () => {
    const me: Me = { kind: "session", email: "a@example.com" };
    const session = sessionFrom(me, PREFS, () => {});
    expect(session.me).toEqual({ kind: "session", email: "a@example.com", name: null });
    expect(session.prefs.currency).toBe("EUR");
  });

  it("has no sign-in to offer when the deployment has no provider", () => {
    // A button that sends somebody to a route which 404s is worse than no
    // button, which is the whole reason `/me` answers this question.
    expect(sessionFrom({ kind: "session" }, PREFS, () => {}).signIn).toBeNull();
    expect(
      sessionFrom({ kind: "session", sign_in: "/auth/login" }, PREFS, () => {}).signIn,
    ).toBe("/auth/login");
  });
});

describe("signInHref", () => {
  const at = (pathname: string, search = "") =>
    ({ pathname, search }) as unknown as Location;

  it("offers nothing when there is nowhere to sign in", () => {
    expect(signInHref(null, at("/"))).toBeNull();
  });

  it("comes back to the screen the reader was on", () => {
    expect(signInHref("/auth/login", at("/portfolio", "?tab=fees"))).toBe(
      "/auth/login?next=" +
        encodeURIComponent("/portfolio?tab=fees") +
        "&wall=portfolio",
    );
  });

  it("names the prompt pressed: the page's own, or the one the caller names", () => {
    expect(signInHref("/auth/login", at("/ticker/NVDA"))).toMatch(/&wall=ticker$/);
    expect(signInHref("/auth/login", at("/"))).toMatch(/&wall=home$/);
    expect(signInHref("/auth/login", at("/review"), "chat")).toMatch(/&wall=chat$/);
  });

  it("translates the dev server's base back to where the shell really lives", () => {
    // Under `npm run dev` the document is served by Vite under its asset base.
    // That path on the API's origin — where the round trip always finishes,
    // because it is the redirect URI Google has registered — is a static-file
    // route that 404s.
    expect(signInHref("/auth/login", at("/next-assets/portfolio"))).toBe(
      "/auth/login?next=" + encodeURIComponent("/portfolio") + "&wall=portfolio",
    );
    expect(signInHref("/auth/login", at("/next-assets/"))).toBe(
      "/auth/login?next=" + encodeURIComponent("/") + "&wall=home",
    );
  });
});

describe("sessionFrom", () => {
  const prefs = PREFS;

  it("carries the bank allowlist's answer onto the session", () => {
    const me: Me = { kind: "session", email: "a@b.c", bank: true };
    expect(sessionFrom(me, prefs, () => {}).bank).toBe(true);
  });

  it("reads an absent flag as no", () => {
    // An API that predates the field, or a deployment with no bank configured
    // at all: either way the rail entry stays out rather than appearing and
    // leading to a 403.
    const me: Me = { kind: "session", email: "a@b.c" };
    expect(sessionFrom(me, prefs, () => {}).bank).toBe(false);
  });
});
