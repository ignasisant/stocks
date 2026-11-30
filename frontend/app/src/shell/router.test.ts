/**
 * What a URL means, including the bookmarks this app inherited.
 *
 * `routeFor` is the pure half of the router: the redirects that would hurt if
 * they were wrong are the old `/?ticker=SYM` links, which the old app served
 * from any page and which live on in bookmarks and old digests.
 */

import { describe, expect, it, vi } from "vitest";

import {
  KEEP_MS,
  depth,
  navigate,
  push,
  recalled,
  routeFor,
  takeRestore,
  viewQuery,
} from "./router";

/** A window with just enough history and location for `push` and `navigate`. */
function browser(pathname: string, scrollY = 120) {
  const location = { pathname, search: "" };
  const scrolled: [number, number][] = [];
  const events: string[] = [];
  let state: unknown = null;
  vi.stubGlobal(
    "PopStateEvent",
    class {
      constructor(public type: string) {}
    },
  );
  vi.stubGlobal("window", {
    location,
    scrollY,
    scrollTo: (x: number, y: number) => scrolled.push([x, y]),
    dispatchEvent: (event: { type: string }) => events.push(event.type),
    history: {
      get state() {
        return state;
      },
      pushState: (next: unknown, _title: string, href: string) => {
        state = next;
        const [path = "", query = ""] = href.split("?");
        location.pathname = path;
        location.search = query ? `?${query}` : "";
      },
    },
  });
  return { scrolled, events };
}

describe("routeFor", () => {
  it("opens the page the path names", () => {
    expect(routeFor("portfolio", "?tab=fees").page).toBe("portfolio");
    expect(routeFor("", "").page).toBe("home");
  });

  it("sends an old ?ticker= bookmark to the ticker page, from any page", () => {
    expect(routeFor("", "?ticker=ASML.AS").page).toBe("ticker");
    expect(routeFor("earnings", "?ticker=AAPL").page).toBe("ticker");
    expect(routeFor("", "?ticker=ASML.AS").params.get("ticker")).toBe("ASML.AS");
  });

  it("does not jump for an empty ticker", () => {
    expect(routeFor("sector", "?ticker=").page).toBe("sector");
  });
});

describe("depth", () => {
  it("counts the in-app steps a visit has taken, from history's own state", () => {
    let state: unknown = null;
    vi.stubGlobal("window", {
      history: {
        get state() {
          return state;
        },
        pushState: (next: unknown) => {
          state = next;
        },
      },
    });
    try {
      expect(depth()).toBe(0);
      push("/app/portfolio");
      push("/app/ticker?ticker=AAPL");
      expect(depth()).toBe(2);
      state = { depth: 1 }; // the browser's back button
      expect(depth()).toBe(1);
      state = { other: true };
      expect(depth()).toBe(0);
    } finally {
      vi.unstubAllGlobals();
    }
  });
});

describe("navigate", () => {
  it("leaves the scroll to the next page, which starts at the top once drawn", () => {
    const { scrolled, events } = browser("/");
    try {
      takeRestore();
      navigate("/portfolio");
      expect(events).toEqual(["popstate"]);
      // Not now: the page on screen stays until the next one can render.
      expect(scrolled).toEqual([]);
      expect(takeRestore()).toBe(0);
      expect(takeRestore()).toBeNull();
    } finally {
      vi.unstubAllGlobals();
    }
  });

  it("scrolls now when the address is the one already on screen", () => {
    const { scrolled } = browser("/portfolio");
    try {
      navigate("/portfolio");
      expect(scrolled).toEqual([[0, 0]]);
      // Nothing left for the page: a tab switched later must not jump.
      expect(takeRestore()).toBeNull();
    } finally {
      vi.unstubAllGlobals();
    }
  });

  it("brings a screen left minutes ago back where the reader left it", () => {
    vi.useFakeTimers();
    const { scrolled } = browser("/home", 840);
    try {
      navigate("/ticker?ticker=AAPL");
      takeRestore();
      vi.advanceTimersByTime(60_000);
      navigate("/home");
      expect(takeRestore()).toBe(840);
      // Arrived at another address: nothing scrolled before the page drew.
      expect(scrolled).toEqual([]);
    } finally {
      vi.useRealTimers();
      vi.unstubAllGlobals();
    }
  });

  it("finds the same screen under its other address", () => {
    vi.useFakeTimers();
    browser("/", 300);
    try {
      navigate("/portfolio");
      takeRestore();
      navigate("/home");
      expect(takeRestore()).toBe(300);
    } finally {
      vi.useRealTimers();
      vi.unstubAllGlobals();
    }
  });

  it("opens a screen left too long ago at the top", () => {
    vi.useFakeTimers();
    browser("/home", 840);
    try {
      navigate("/portfolio");
      takeRestore();
      vi.advanceTimersByTime(KEEP_MS + 1);
      navigate("/home");
      expect(takeRestore()).toBe(0);
    } finally {
      vi.useRealTimers();
      vi.unstubAllGlobals();
    }
  });

  it("keeps each ticker's scroll apart", () => {
    vi.useFakeTimers();
    browser("/ticker", 500);
    try {
      navigate("/ticker?ticker=MSFT");
      takeRestore();
      navigate("/ticker?ticker=NVDA");
      expect(takeRestore()).toBe(0);
    } finally {
      vi.useRealTimers();
      vi.unstubAllGlobals();
    }
  });
});

describe("recalled", () => {
  const saved = (views: Record<string, string>) => (page: string) =>
    views[page] ?? null;

  it("points a bare link at the view its page was left on", () => {
    expect(recalled("/portfolio", "today", saved({ portfolio: "tab=risk" }))).toBe(
      "/portfolio?tab=risk",
    );
    expect(recalled("/", "today", saved({ home: "tab=x" }))).toBe("/?tab=x");
  });

  it("lets a link that says what to open win", () => {
    expect(
      recalled("/portfolio?tab=fees", "today", saved({ portfolio: "tab=risk" })),
    ).toBe("/portfolio?tab=fees");
  });

  it("resets a page whose own menu entry is tapped", () => {
    expect(recalled("/portfolio", "portfolio", saved({ portfolio: "tab=risk" }))).toBe(
      "/portfolio",
    );
  });

  it("leaves a link alone when its page kept nothing", () => {
    expect(recalled("/portfolio", "today", saved({ portfolio: "" }))).toBe(
      "/portfolio",
    );
    expect(recalled("/portfolio", "today", saved({}))).toBe("/portfolio");
  });

  it("keeps the hash after the restored query", () => {
    expect(recalled("/portfolio#top", "today", saved({ portfolio: "tab=tax" }))).toBe(
      "/portfolio?tab=tax#top",
    );
  });
});

describe("viewQuery", () => {
  it("keeps only the params a page remembers", () => {
    const params = new URLSearchParams("tab=risk&tour=1&chat=open");
    expect(viewQuery("portfolio", params)).toBe("tab=risk");
  });

  it("keeps nothing for a page that remembers nothing", () => {
    expect(viewQuery("ticker", new URLSearchParams("ticker=AAPL"))).toBe("");
  });
});

describe("navigate with kept views", () => {
  function session() {
    const items = new Map<string, string>();
    return {
      get length() {
        return items.size;
      },
      key: (i: number) => [...items.keys()][i] ?? null,
      getItem: (k: string) => items.get(k) ?? null,
      setItem: (k: string, v: string) => void items.set(k, v),
      removeItem: (k: string) => void items.delete(k),
    };
  }

  it("brings a page back on the tab it was left on, by a bare link", () => {
    browser("/today");
    const w = window as unknown as {
      location: { search: string };
      sessionStorage: unknown;
    };
    w.sessionStorage = session();
    try {
      w.location.search = "?tab=personal";
      navigate("/portfolio?tab=risk");
      navigate("/today");
      expect(window.location.search).toBe("?tab=personal");
      navigate("/portfolio");
      expect(window.location.search).toBe("?tab=risk");
      // Its own menu entry, tapped on it, is the way back to the default.
      navigate("/portfolio");
      expect(window.location.search).toBe("");
    } finally {
      vi.unstubAllGlobals();
    }
  });
});
