/// <reference types="vitest/config" />
import react from "@vitejs/plugin-react";
import { defineConfig, loadEnv, type Plugin } from "vite";
import { sonnerNoRuntimeCss } from "./vite.sonner";

// `server.py` inlines `ds_vars_css(themed=True)` in place of the <!--AG-TOKENS--> marker
// before the document goes out; `npm run dev` serves index.html untouched, so
// without this the page paints with every `--ag-*` undefined. Same tokens, same
// source — read over the API the dev server already proxies.
function devTokens(): Plugin {
  return {
    name: "ag-dev-tokens",
    apply: "serve",
    async transformIndexHtml(html) {
      try {
        const response = await fetch("http://localhost:8501/api/v1/design/tokens");
        const { css, tokens } = (await response.json()) as {
          css?: string;
          tokens: Record<string, string>;
        };
        // An API from before the light theme (prod, through the dashboard's
        // proxy) has no `css`: paint the dark block it does have.
        const rule =
          css ??
          `:root{${Object.entries(tokens)
            .map(([name, value]) => `--ag-${name}:${value};`)
            .join("")}}`;
        return html.replace("<!--AG-TOKENS-->", `<style>${rule}</style>`);
      } catch {
        // The app is not up yet: the page still loads, unstyled, and a reload
        // once it is running picks the tokens up.
        return html;
      }
    },
  };
}

// The build lands inside the Python
// package so a source deploy, the wheel and a plain checkout all serve the
// page without anyone needing Node. That means the bundle is committed — see
// frontend/README.md for why, and `npm run build` is the only thing that
// should ever change it.
export default defineConfig(({ mode }) => ({
  // vitest drops css by default; sonner-csp.test.ts reads sonner's file
  test: { css: { include: [/sonner\/dist\/styles\.css/] } },
  plugins: [sonnerNoRuntimeCss(), react(), devTokens()],
  base: "/next-assets/",
  build: {
    outDir: "../../src/stocks/web/static/app",
    emptyOutDir: true,
    // `.vite/manifest.json`, committed with the bundle: the server reads it
    // to preload the chunk a page will lazy-load (`web/server.py`,
    // `_page_hints`), so it travels beside the shell's bundle instead of
    // after it has run.
    manifest: true,
    rollupOptions: {
      output: {
        // One chunk per page, so opening Home does not download the tax
        // engine's tables. The shell is the entry and is always paid for.
        //
        // Content-hashed, every one of them: the server marks a hashed name
        // immutable for a year (`web/server.py`), so a returning reader pays
        // for the shell's 270KB once per release instead of once every five
        // minutes, and a release that changes a chunk changes its name — the
        // document, which is never cached, links the new one.
        entryFileNames: "app-[hash].js",
        // `[name]` is the module that produced the chunk, which is the page's
        // own entry file — see shell/pages.ts for why those are named after
        // their page and not all called `Page`.
        chunkFileNames: "[name]-[hash].js",
        assetFileNames: "[name]-[hash][extname]",
      },
    },
  },
  server: {
    // `stocks dashboard --reload` starts this server with STOCKS_VITE set to
    // its own address, and 8501 sends the document with the modules pointed
    // here (`_dev_document` in web/server.py). A URL Vite writes into a module
    // — the brand mark's `?url` import — must then name this server too: left
    // relative it resolves against 8501, which has no source to give.
    origin: loadEnv(mode, ".", "STOCKS_VITE").STOCKS_VITE,
    // `/app/static/` is the logo mirror: the API hands a ticker's logo back as
    // a path on the page's own origin (`api.loaders.logo`), which resolves
    // against this dev server rather than the one holding the mirror — every
    // ticker cell drew a broken image until this proxied too.
    // `/auth` is the app's own sign-in (web/oidc.py). It has to be proxied or
    // the shell's sign-in link 404s against this dev server — and the round
    // trip has to *finish* on 8501, because that is the redirect URI Google
    // has registered. The cookie it sets is host-only and cookies ignore the
    // port, so coming back here afterwards arrives signed in.
    proxy: {
      "/api": "http://localhost:8501",
      "/app": "http://localhost:8501",
      "/auth": "http://localhost:8501",
    },
    // The rail's brand mark is imported from `src/stocks/web/assets/` — the
    // one the landing already draws, rather than a copy in this app that
    // would be the same logo only until somebody changed one of them. It sits
    // outside this app's root, and a dev server will not read a file it has
    // not been told it may; the repo root is that permission.
    fs: { allow: ["../.."] },
  },
}));
