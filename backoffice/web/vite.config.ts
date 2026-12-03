import react from "@vitejs/plugin-react";
import { defineConfig, type Plugin } from "vite";

// `npm run dev` serves the page with Vite and sends /api and the fonts to a
// running `uv run backoffice`, which also hands over the design tokens that
// the built page gets injected at <!--AG-TOKENS-->.
const BACKEND = "http://127.0.0.1:8600";

function devTokens(): Plugin {
  return {
    name: "backoffice-dev-tokens",
    apply: "serve",
    async transformIndexHtml(html) {
      try {
        const head = await (await fetch(`${BACKEND}/api/head`)).text();
        return html.replace("<!--AG-TOKENS-->", head);
      } catch {
        return html;
      }
    },
  };
}

export default defineConfig({
  plugins: [react(), devTokens()],
  server: {
    port: 5180,
    proxy: { "/api": BACKEND, "/lp": BACKEND },
  },
});
