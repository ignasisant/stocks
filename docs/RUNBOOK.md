# Runbook

What to do when MyBrainStock misbehaves in production. Prod is Cloud Run:
project `topstocks-507209`, region `europe-west1`, service `topstocks`
(staging: `topstocks-staging`). Alerts come from the policies in
`infra/monitoring/` (applied by Terraform, `infra/monitoring.tf`).

First three commands of any incident:

```bash
curl -s https://<service-url>/status        # revision, commit, uptime, storage on?
uv run stocks logs errors --since 2h        # what is actually failing
uv run stocks logs stats --since 2h         # which events, how slow
```

A suspiciously **young `uptime_s`** in `/status` during an incident means the
container is crash-looping — go straight to "Bad deploy / rollback".

`storage: true` only means a bucket is configured. Whether it is *working* is
`.freshness`, in seconds on the instance that answered (`null` = not yet):
`save_failed_s` newer than `save_ok_s` means the bucket is refusing writes
(`save_error` names it; `storage.bucket_failing` in the error log, and every
write since is lost on the next restart). `tick_s` far past the cron's 15 min
or `quote_s` growing during market hours points at the scheduler or the
quote sources.

## Out of memory (instance restarted, `Memory limit of 1024 MiB exceeded`)

The instance stays at 1 GiB — the app has to fit in the free tier, so the
fix is never a bigger instance. On Cloud Run the filesystem is memory too:
anything written at runtime (`data/memo`, R2 restores) counts with the
process.

1. `curl -s https://<service-url>/status | jq .memory` — `rss_mb` (the
   process), `cgroup_mb` against `limit_mb` (what the OOM killer reads,
   files included), `memo_mb` (the disk memo), `threads`.
2. `uv run stocks logs tail --since 24h --event mem.step` — every request,
   or burst of overlapping ones, that grew the process by 20 MB or more.
   `concurrent: 1` names the culprit; above 1 the line lists every path that
   ran together and the growth is shared — read it as a lead.
3. A `cgroup_mb` well above `rss_mb` means files: check `memo_mb` and the
   `disk_max` of the memo that grew (`loaders/`).
4. What is *holding* the memory: `/status` `.memory.caches` lists the memos
   with the most (`cache_mb` in all, an estimate of the arrays they keep).
   `--event mem.sample` gives the same level every 5 minutes while requests
   come in, with the top five memos in `top` — the climb between steps.
   Its `malloc_live_mb`, `malloc_free_mb` and `py_blocks` say what the climb
   is: live buffers, freed heap glibc keeps, or live Python objects. `rss_mb`
   climbing while all three hold still points at fragmentation, or at
   memory neither allocator counts.
5. `--event mem.trim` — after a burst that grew the process 10 MB past the
   last trim (at most every 30 s): `freed_mb` is what the garbage collector
   and `malloc_trim` handed back, `swept` the expired memo entries dropped.
   Trims that free little while `rss_mb` keeps climbing mean the memory is
   live: shrink the memo in `caches`, not the allocator.

## Alert: `/healthz` down (uptime check)

The service isn't answering at all.

1. `gcloud run services describe topstocks --region europe-west1` — look at
   the Ready condition and the serving revision.
2. Revision unhealthy right after a deploy → roll back (below).
3. No recent deploy → check quota/billing (budget email?) and Cloud Run
   outages, then `uv run stocks logs tail --since 30m` for boot errors
   (a bad `STOCKS_SECRETS_TOML` version fails the boot).

## Alert: ERROR logs

1. `uv run stocks logs errors --since 2h` — the stack traces are inline.
2. `uv run stocks logs stats --since 2h --by event` — one page or everything?
3. One user affected? `uv run stocks logs tail --user <slug> --since 2h` gives
   their timeline; the slug is also the data dir name under `data/users/`.

Known shapes:

- **yfinance / market data**: Yahoo throttles datacenter IPs. The app already
  degrades (banner + cached sections keep rendering); a burst of
  `YFRateLimitError` is weather, not an incident. Only act if it never
  recovers: consider raising cache TTLs or reducing fetch fan-out.
- **Storage/R2 errors**: logins fail closed ("storage restore failed") rather
  than showing empty books. Check Cloudflare status; nothing to fix app-side —
  sessions recover on the next run once R2 answers.
- **Free-LLM chain exhausted**: `llm.free.answered` disappears,
  `llm.free.global_cap` events appear, users see the cap message. Raise
  `FREE_LLM_GLOBAL_DAILY_CAP` (env overlay wins over secrets) or wait for the
  UTC midnight reset.

## Alert: import stuck

Someone uploaded a statement and it never reached their book
(`import.stuck`, `notify/import_alert.py`). `kind=failed` stopped at `stage`;
`kind=format` is a known broker whose columns were renamed (`missing`, `linked`):
add the new header to its parser;
`kind=abandoned` previewed rows and did not commit within 30 minutes (found
by the warm's sweep, so it can arrive hours later on a quiet day).

1. `uv run stocks logs tail --since 24h --user <slug> --grep import` — the
   upload, preview, refusal and crash lines of that attempt, in order.
2. `uv run stocks imports show <diagnostic_id>` / `replay <id>` — the file's
   shape (headers, delimiter, skip reasons), never its values.
3. A broker nobody parses yet is a parser to write; a model miss on a known
   one is a `prefer`/autodetect bug; `browser_read` is the phone's picker.

## Bad deploy / rollback

A deploy that fails to boot never reaches users: `scripts/deploy.sh` puts the
new revision up with 0% traffic under the `candidate` tag, smoke-tests it on
its own URL, and promotes it only if `/livez` and `/status` answer with the
expected revision name. What needs a rollback is the other kind — the revision
that boots fine and is wrong.

```bash
./scripts/rollback.sh prod --list          # ready revisions, * marks the serving one
./scripts/rollback.sh prod                 # -> previous ready revision (confirms first)
./scripts/rollback.sh prod topstocks-00018-h6r   # -> that exact revision
```

It shifts traffic and then reads `/status` back to prove the rollback took.
The manual equivalent, if the script is unavailable:

```bash
gcloud run revisions list --service topstocks --region europe-west1
gcloud run services update-traffic topstocks --region europe-west1 \
  --to-revisions <last-good-revision>=100
```

`/status` also names the commit the serving revision was built from, so
"is prod on the last version?" is `curl .../status` against `git log`, not a
comparison of build timestamps. Revisions deployed before commit stamping
answer `"commit": "dev"`; for those, `gcloud run revisions describe <rev>
--format='value(metadata.labels.commit)'` is empty too and the build-source
timestamp is the only clue left.

Rollback is traffic-only and instant; the bad revision keeps existing. It can
only reach back as far as the images Artifact Registry still holds — the
cleanup policy (`infra/registry-cleanup-policy.json`) keeps the 2 newest
unconditionally, so rollback reaches the previous release; older than that is
a redeploy of the old commit. Fix forward on a branch, let CI go green, then
`./scripts/deploy.sh prod`.

## Data: corrupt or lost user data

Backups are daily bucket snapshots, restore-drilled monthly (see README
"Backups & restore"). A `backup.stale` ERROR means the nightly snapshot or the
monthly drill is late or failed: check the backup workflow's runs first.

```bash
uv run stocks backup list
uv run stocks backup restore <stamp> --only data/users/<slug>/   # one account
uv run stocks backup restore <stamp>                             # everything
```

A running container keeps its own copy of every account it has served, so
tell it to look again:

```bash
uv run stocks account refresh <email or slug>   # one account, no deploy
```

Their next visit, 60 s later at most, reads the bucket's copy. After restoring
**everything**, redeploy instead. Verify with the account's timeline:
`uv run stocks logs tail --user <slug>` shows a `storage.restore` per file.

To repair one file by hand: write it to the bucket, then refresh. Until the
refresh lands the app cannot overwrite `portfolio.db` or `watchlist.yaml` with
its older copy: that write is refused (`storage.conflict`), the bucket's
version comes down, and the reader is asked to try again. The other files
(prefs, chat…) have no such guard, so refresh right after writing them.

## Secrets rotation

Prod reads `STOCKS_SECRETS_TOML` from Secret Manager `topstocks-secrets`,
**pinned to a version number**. Rotating anything (OIDC client, R2 keys,
LLM keys, `[chat] enc_key`):

1. `gcloud secrets versions add topstocks-secrets --data-file=<new toml>`
2. Redeploy pointing at it:
   `./scripts/deploy.sh prod --secret topstocks-secrets:<new-version>`
3. Never paste the local dev `secrets.toml` — its `redirect_uri` is
   localhost and breaks Google login for everyone.

Rotating R2 keys also needs the four `STOCKS_STORAGE_*` GitHub Actions
secrets updated (Terraform manages them: `cd infra && terraform apply`), or
the notify/backup crons start failing.

## Crons (GitHub Actions)

Notifications (`notify.yml`: alerts, reminder), snapshots (`backup.yml`).
The briefing, digest and weekly review are scheduled runs inside the app
(Cloud Scheduler → `/api/v1/schedule/tick`; `schedule.tick` / `schedule.run`
in the logs). A red run emails the repo owner. They are stateless: fix the
cause and `gh workflow run <name>` to re-run; a missed digest is not worth
backfilling.

## Cost spike (budget alert email)

1. Cloud Console → Billing → Reports, group by SKU. The usual suspects:
   Cloud Run instance time (did `min-instances` change? traffic spike?) and
   egress.
2. `uv run stocks logs usage --since 7d` — real people, or a crawler/abuser?
   Accounts and browser addresses per day, next to the page views they made;
   a single hammering IP shows up in `logs tail --http`.
3. Prod should already run with `--min-instances 0` (the default): check
   `gcloud run services describe topstocks --format='value(spec.template.metadata.annotations)'`
   for `minScale`. A redeploy with plain `./scripts/deploy.sh prod` puts it
   back to 0; lower `--max-instances` in the script for a traffic spike.
4. Chat runs hold the instance open while they answer a reader who left
   (`api/runs.py`, at most `HOLD_S` each). `chat.run_ended` events count them;
   a flood of long ones is a client resending, not readers.

The alert itself is `topstocks-budget` (`scripts/setup_budget.sh`): 10 EUR a
month, emails at 0.50 / 1 / 5 / 10 EUR.
