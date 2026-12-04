# Backoffice

Local page for the owner: who uses MyBrainStock and how. It shows every
account with its last use, active days, AI questions, tokens and cost,
thumbs, feedback and imported portfolio, plus daily active accounts, signups
and AI questions over 30 days.

It runs on `127.0.0.1` only, has no login and is never deployed (it is left
out of the image by `.dockerignore`). The data comes from production and is
only read:

- **Accounts:** read from the R2 bucket when its keys are set
  (`STOCKS_STORAGE_*` env vars, or `[storage]` in the repo root's
  `secrets.toml`).
  Without the keys it reads this checkout's `data/users/`, which is an old
  copy; the page then shows "Cuentas: copia local".
- **Logs:** 30 days of Cloud Logging lines that name an account, read with
  your `gcloud` login (`gcloud auth login`, project `topstocks-507209`). They
  are cached in `data/backoffice/logs.jsonl`, so a refresh only fetches newer
  lines.

Nothing is written to the bucket or to `data/users/`: `collect.guard()` makes
every storage writer raise. Account files are copied into
`data/backoffice/cache/`, which is git-ignored because it holds e-mails.

## Run

```bash
cd backoffice
(cd web && npm install && npm run build)   # once, and after changing web/
uv run backoffice                          # http://127.0.0.1:8600
```

Options:

- `--refresh`: rebuild the data before serving.
- `--once`: rebuild the data, print a summary and exit.
- `--days N`: change the window (default 30).
- `--port`: change the port (default 8600).
- `--no-open`: do not open the browser.

The "Actualizar" button on the page rebuilds the data in the background. That
takes about 10 s once the log cache is warm.

The data also rebuilds on its own when it is more than an hour old: opening
the page (or coming back to its tab) shows the last copy and refreshes it in
the background. A refresh that fails is not retried on its own for another
hour; the button still works.

## Develop

```bash
uv run backoffice --no-open        # API on :8600
cd web && npm run dev              # Vite with HMR on :5180, /api proxied
uv run pytest -q                   # collector tests
cd web && npm run build            # prettier, oxlint, tsc, vitest, vite
```

The page uses the app's design tokens (`stocks.web.ds`) and fonts, so it
follows the app's dark and light themes.
