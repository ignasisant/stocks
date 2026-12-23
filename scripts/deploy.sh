#!/usr/bin/env bash
# Deploy to Cloud Run — staging or prod, named every time; prod behind a CI
# check, and a typed confirm only when the deploy would take commits away.
#
# Usage:
#   ./scripts/deploy.sh staging            # -> topstocks-staging
#   ./scripts/deploy.sh prod               # -> topstocks (gated)
#   ./scripts/deploy.sh prod --min-instances 1    # warm 24/7, and billed for it
#   ./scripts/deploy.sh staging --secret topstocks-secrets-staging:3
#   ./scripts/deploy.sh prod --no-canary   # old behaviour: traffic on deploy
#   ./scripts/deploy.sh prod --allow-unmerged     # ship a branch tip anyway
#
# Both services are source deploys of this checkout (same as the manual
# command in the runbook). Settings the flags below don't mention are
# preserved from the service's current configuration — including the
# STOCKS_SECRETS_TOML secret binding, which is pinned to a Secret Manager
# *version*: publishing a new secret version does nothing until a deploy (or
# --secret here) points at it. --secret also drops the binding's old name,
# STREAMLIT_SECRETS_TOML, from a service or job that still carries it.
#
# The new revision goes up with NO traffic, under the `candidate` tag, and is
# smoke-tested on its own URL before a single visitor reaches it. A revision
# that fails to boot, or answers /status with the wrong revision name, never
# gets promoted and the currently-serving one keeps taking traffic. To undo a
# promotion afterwards: ./scripts/rollback.sh [staging|prod].
#
# Prod also refuses a commit that is not on origin/main. Deploying a branch tip
# is how prod ends up serving work that main's history does not contain, and
# how the *next* deploy — cut from main, green on CI — silently removes it
# again. --allow-unmerged is the escape hatch, and it still refuses quietly:
# every revision is stamped with its commit, so the gate can list exactly which
# commits a deploy would take away from prod and make you type the service name.
#
# Staging caveat: Google OIDC redirects to the exact URI in the secret, so
# login on staging works only with a staging secret whose [auth] redirect_uri
# is the staging URL (and that URI registered on the OAuth client). Everything
# outside login works with the prod secret.
#
# Requires: gcloud authed on the project; gh CLI (prod gate) authenticated.

set -euo pipefail
cd "$(dirname "$0")/.."

PROJECT="${STOCKS_GCP_PROJECT:-topstocks-507209}"
REGION="${STOCKS_GCP_REGION:-europe-west1}"

# No default target: a bare run defaulting to staging would quietly recreate
# the staging service (and its registry images, billed past the free 0.5 GB)
# whenever it had been deleted.
USAGE="usage: $0 staging|prod [--min-instances N] [--secret NAME:VER] [--no-canary] [--allow-unmerged]"
ENV="${1:-}"
if [ -z "$ENV" ]; then
    echo "$USAGE" >&2
    exit 1
fi
shift

MIN_INSTANCES=""
SECRET=""
CANARY=1
ALLOW_UNMERGED=0
while [ $# -gt 0 ]; do
    case "$1" in
        --min-instances) MIN_INSTANCES="$2"; shift 2 ;;
        --secret) SECRET="$2"; shift 2 ;;
        --no-canary) CANARY=0; shift ;;
        --allow-unmerged) ALLOW_UNMERGED=1; shift ;;
        *) echo "unknown flag: $1" >&2; exit 1 ;;
    esac
done

case "$ENV" in
    prod)
        SERVICE="${STOCKS_GCP_SERVICE:-topstocks}"
        # min 0: the app has to stay inside the free tier. A minimum instance
        # is billed every idle second of the month — around 12 EUR at 1 vCPU
        # and 1 GiB — while with min 0 only the seconds spent serving requests
        # count (about 20 h a month in September 2026, against a free tier of
        # 50 vCPU-hours and 100 GiB-hours). The instance stays warm anyway:
        # the stocks-healthz uptime check (infra/monitoring.tf) hits /livez
        # every 5 minutes from several regions, well inside the idle window
        # Cloud Run waits before scaling to zero, and idle time between
        # requests is not billed. A visitor meets a cold start only after an
        # OOM, a deploy or a scale-in Cloud Run decides on its own.
        MIN_INSTANCES="${MIN_INSTANCES:-0}"
        # One replica, not three: each process pulls an account's files from
        # the bucket once and then works on its local copy
        # (accounts.restore_account), so two replicas would each hold their
        # own copy of a book and diverge on the first write. Concurrency is 80
        # — one instance is plenty here.
        MAX_INSTANCES=1
        ;;
    staging)
        SERVICE="${STOCKS_GCP_SERVICE:-topstocks}-staging"
        MIN_INSTANCES="${MIN_INSTANCES:-0}" # scale-to-zero: staging is free when idle
        MAX_INSTANCES=1
        ;;
    *) echo "$USAGE" >&2
       exit 1 ;;
esac

describe() {
    gcloud run services describe "$SERVICE" --project "$PROJECT" \
        --region "$REGION" --format "value($1)"
}

# The revision taking the traffic. `status.traffic` also lists revisions a tag
# keeps reachable at 0%, and in no useful order: the first entry is not it.
serving_revision() {
    gcloud run services describe "$SERVICE" --project "$PROJECT" \
        --region "$REGION" --flatten status.traffic \
        --format "csv[no-heading](status.traffic.percent,status.traffic.revisionName)" \
        | awk -F, '$1 + 0 > top { top = $1 + 0; name = $2 } END { print name }'
}

# The commit this deploy ships, stamped onto the revision below so that "what
# is prod running" is a label and a /status field rather than an inference from
# build timestamps. Staging may ship a dirty tree; say so in the stamp.
# --untracked-files=all, not `git diff`: the deploy uploads the working tree,
# so a file that was never added ships just the same as a modified one. Files
# .gitignore already covers (secrets.toml, portfolio.db, the statements folder)
# do not show up here and do not reach the build context either — .gcloudignore
# includes .gitignore.
# The upload set itself, not an inference from .gitignore: gcloud reads only
# the root .gitignore through .gcloudignore's #!include, so a nested one
# (infra/.gitignore hiding terraform.tfstate) does nothing here. Every deploy
# up to 2026-09-27 shipped the state file, every secret in plaintext, to the
# run-sources bucket for exactly that reason. Refuse before a byte goes up.
LEAK="$(gcloud meta list-files-for-upload . 2>/dev/null \
    | grep -Ei '(^|/)(\.env|secrets\.toml|\.notify_secrets\.env)$|\.tfstate|terraform\.tfvars$|^infra/|\.pem$|\.key$|^data/users/' \
    || true)"
if [ -n "$LEAK" ]; then
    echo "error: these files would be uploaded with the source — add them to .gcloudignore:" >&2
    echo "$LEAK" >&2
    exit 1
fi

SHA="$(git rev-parse HEAD)"
DIRTY="$(git status --porcelain --untracked-files=all)"
STAMP="$SHA"
if [ -n "$DIRTY" ]; then
    STAMP="$SHA-dirty"
fi

if [ "$ENV" = "prod" ]; then
    if [ -n "$DIRTY" ]; then
        echo "error: working tree not clean — prod deploys ship exactly one commit" >&2
        echo "$DIRTY" >&2
        echo "Commit it, or add it to .gitignore if it must not ship." >&2
        exit 1
    fi
    # The CI gate: this commit must have a green `ci` run on GitHub.
    STATUS="$(gh run list --workflow ci --commit "$SHA" \
        --json conclusion --jq '.[0].conclusion' 2>/dev/null || echo none)"
    if [ "$STATUS" != "success" ]; then
        echo "error: no green CI run for $SHA (found: $STATUS)." >&2
        echo "Push the commit and wait for ci.yml, or check: gh run list" >&2
        exit 1
    fi
    # The merge gate: this commit must already be on origin/main. A branch tip
    # that passes CI passes every other check here too, which is exactly how
    # prod comes to serve a commit main never took.
    git fetch --quiet origin main 2>/dev/null \
        || echo "warning: could not reach origin — ancestry uses the local origin/main" >&2
    if ! git merge-base --is-ancestor "$SHA" origin/main 2>/dev/null; then
        if [ "$ALLOW_UNMERGED" = 0 ]; then
            echo "error: ${SHA:0:10} is not on origin/main." >&2
            echo "Ahead of main by $(git rev-list --count origin/main..HEAD 2>/dev/null || echo '?') commit(s):" >&2
            git log --oneline origin/main..HEAD >&2 2>/dev/null || true
            echo "Merge the PR first, or ship it as-is with --allow-unmerged." >&2
            exit 1
        fi
        echo "warning: ${SHA:0:10} is not on origin/main — shipping it anyway." >&2
    fi

    # What this deploy would take AWAY. The revision serving now carries the
    # commit it was built from as a label; if that commit is not an ancestor of
    # HEAD, the deploy is not a fast-forward and prod loses the difference.
    LOSES=""
    LIVE_REV="$(serving_revision)"
    if [ -n "$LIVE_REV" ]; then
        LIVE_SHA="$(gcloud run revisions describe "$LIVE_REV" --project "$PROJECT" \
            --region "$REGION" --format 'value(metadata.labels.commit)' 2>/dev/null || true)"
        LIVE_SHA="${LIVE_SHA%-dirty}"
        if [ -z "$LIVE_SHA" ]; then
            echo "note: $LIVE_REV predates commit stamping — cannot tell what prod runs." >&2
        elif ! git cat-file -e "${LIVE_SHA}^{commit}" 2>/dev/null; then
            echo "note: prod runs $LIVE_SHA, which this checkout does not have. Fetch it." >&2
        elif ! git merge-base --is-ancestor "$LIVE_SHA" HEAD; then
            LOSES="$(git log --oneline "HEAD..$LIVE_SHA")"
        fi
    fi

    if [ -n "$LOSES" ]; then
        echo >&2
        echo "WARNING: $SERVICE serves ${LIVE_SHA:0:10}, which this commit does not contain." >&2
        echo "Deploying ${SHA:0:10} REMOVES this from production:" >&2
        echo "$LOSES" | sed 's/^/  /' >&2
        echo >&2
        printf "Type the service name (%s) to ship it anyway: " "$SERVICE"
        read -r reply
        [ "$reply" = "$SERVICE" ] || { echo "aborted"; exit 1; }
    else
        # A fast-forward: every gate above has passed and the canary below
        # still smoke-tests before promoting, so a [y/N] here would only be
        # typed on reflex. Show what goes out instead of asking.
        echo "Deploying ${SHA:0:10} to PRODUCTION ($SERVICE)."
        if [ -n "${LIVE_SHA:-}" ] && git cat-file -e "${LIVE_SHA}^{commit}" 2>/dev/null; then
            ADDS="$(git log --oneline --first-parent "$LIVE_SHA..HEAD")"
            if [ -n "$ADDS" ]; then
                echo "New since ${LIVE_SHA:0:10}:"
                echo "$ADDS" | sed 's/^/  /'
            else
                echo "Same commit prod already runs (${LIVE_SHA:0:10})."
            fi
        fi
    fi
fi

# A first deploy has no revision to keep serving, so --no-traffic would leave
# the service with nowhere to send requests. Canary from the second one on.
if [ "$CANARY" = 1 ] && ! describe status.url >/dev/null 2>&1; then
    echo "note: $SERVICE does not exist yet — first deploy takes traffic directly"
    CANARY=0
fi

ARGS=(
    run deploy "$SERVICE"
    --source .
    --project "$PROJECT"
    --region "$REGION"
    --port 8080
    --min-instances "$MIN_INSTANCES"
    --max-instances "$MAX_INSTANCES"
    # The instance's shape, said on every deploy so it lives here and not only
    # in whatever revision came last. Sized for the free tier: CPU billed only
    # while a request runs (throttled), and no startup boost, which bills a
    # second vCPU through every cold start a scale-to-zero service makes.
    --cpu 1
    --memory 1Gi
    --concurrency 80
    --timeout 300
    # Off: one instance (MAX_INSTANCES) has nothing to stick to, and the
    # GAESA cookie affinity set on every response made Google's front end
    # serve the app's `public` answers as `private` (PERF-10).
    --no-session-affinity
    --cpu-throttling
    --no-cpu-boost
    # Update, never set: --labels/--set-env-vars would drop everything the
    # service already carries, including the secrets binding's siblings.
    --update-labels "commit=$STAMP"
    # Boot warm (stocks.api.warm) only where an instance idles and restarts
    # with nobody waiting; a scale-to-zero service boots for a reader.
    --update-env-vars "STOCKS_COMMIT=$STAMP,GOOGLE_CLOUD_PROJECT=$PROJECT,STOCKS_BOOT_WARM=$([ "$MIN_INSTANCES" -ge 1 ] && echo 1 || echo 0)"
)
# Whether a service or job still binds the secrets file under its old name.
legacy_secret() {
    gcloud run "$@" --project "$PROJECT" --region "$REGION" \
        --format 'value(spec.template.spec.containers[0].env[].name,spec.template.spec.template.spec.containers[0].env[].name)' \
        2>/dev/null | tr ';\t' '\n\n' | grep -qx STREAMLIT_SECRETS_TOML
}

if [ -n "$SECRET" ]; then
    ARGS+=(--update-secrets "STOCKS_SECRETS_TOML=$SECRET")
    if legacy_secret services describe "$SERVICE"; then
        ARGS+=(--remove-secrets STREAMLIT_SECRETS_TOML)
    fi
fi
if [ "$CANARY" = 1 ]; then
    ARGS+=(--no-traffic --tag candidate)
fi

echo "gcloud ${ARGS[*]}"
gcloud "${ARGS[@]}"

URL="$(describe status.url)"
REVISION="$(describe status.latestCreatedRevisionName)"

# /livez, never /healthz: on Cloud Run Google's frontend answers /healthz
# itself before the request reaches the container, so a check on that path
# says "ok" even when the app is dead. See src/stocks/web/server.py.
#
# Staging is a private service — an unauthenticated curl gets a Google 403 at
# the edge — so fall back to an identity token when the open request bounces.
#
# `curl -f` does not fail on a 3xx — it returns success with an empty body, so
# a redirected probe shows up as a blank line and looks like silence. The HTTP
# code is read explicitly, and a redirect is reported as what it is: the app
# bouncing the tagged candidate hostname to the canonical one, where the
# revision already serving would answer. Exit 2 means that; retrying cannot fix
# it, so smoke() gives up immediately instead of sleeping ten times.
probe() {
    local target="$1" raw code body
    raw="$(curl -sS --max-time 20 -w '\n%{http_code}' "$target" 2>/dev/null || true)"
    code="${raw##*$'\n'}"
    case "$code" in
        401|403)
            raw="$(curl -sS --max-time 20 -w '\n%{http_code}' \
                -H "Authorization: Bearer $(gcloud auth print-identity-token)" \
                "$target" 2>/dev/null || true)"
            code="${raw##*$'\n'}"
            ;;
    esac
    body="${raw%$'\n'*}"
    case "$code" in
        200) printf '%s' "$body"; return 0 ;;
        3??) echo "  $target answered $code — redirected off the candidate host." >&2
             echo "  The canonical-host redirect must exempt this path (server.py" >&2
             echo "  _NEVER_REDIRECT), or the smoke test reads the old revision." >&2
             return 2 ;;
        *)   return 1 ;;
    esac
}

# One anonymous read through the whole stack — gate, caller resolution, JSON.
# /livez proves the process is up; this proves the API answers. A 500 here
# blocks the promotion. A 503 is the
# app saying "upstream is down" on purpose — Yahoo throttling a fresh IP — and
# says nothing about the revision, so it only warns; so does no answer at all,
# since a cold demo book on a throttled IP can be slow without being broken.
API_SMOKE_PATH="/api/v1/me"
api_smoke() {
    local target="$1$API_SMOKE_PATH" code
    code="$(curl -sS -o /dev/null --max-time 60 -w '%{http_code}' "$target" 2>/dev/null || true)"
    case "$code" in
        401|403)
            code="$(curl -sS -o /dev/null --max-time 60 -w '%{http_code}' \
                -H "Authorization: Bearer $(gcloud auth print-identity-token)" \
                "$target" 2>/dev/null || true)"
            ;;
    esac
    case "$code" in
        200) echo "  $API_SMOKE_PATH $code"; return 0 ;;
        503) echo "  warning: $API_SMOKE_PATH answered 503 (upstream unavailable) — promoting anyway" >&2
             return 0 ;;
        000|"") echo "  warning: $API_SMOKE_PATH gave no answer in 60s — promoting anyway" >&2
             return 0 ;;
        *)   echo "  $API_SMOKE_PATH answered $code to a guest" >&2
             return 1 ;;
    esac
}

# Retry: a scale-to-zero service has to cold-start before it can answer, and
# a freshly tagged URL takes a moment to route.
smoke() {
    local base="$1" i out rc
    for i in 1 2 3 4 5 6 7 8 9 10; do
        rc=0
        out="$(probe "$base/livez")" || rc=$?
        if [ "$rc" = 2 ]; then
            return 1
        fi
        if [ "$rc" = 0 ]; then
            echo "  /livez  $out"
            rc=0
            out="$(probe "$base/status")" || rc=$?
            [ "$rc" = 0 ] || return 1
            echo "  /status $out"
            case "$out" in
                *"\"$REVISION\""*) api_smoke "$base"; return ;;
                *) echo "  expected revision $REVISION" >&2; return 1 ;;
            esac
        fi
        sleep 3
    done
    echo "  no answer from $base/livez after 10 tries" >&2
    return 1
}

if [ "$CANARY" = 1 ]; then
    CANDIDATE_URL="${URL/https:\/\//https://candidate---}"
    echo
    echo "Smoking candidate $REVISION at $CANDIDATE_URL (0% traffic)"
    if ! smoke "$CANDIDATE_URL"; then
        echo >&2
        echo "error: candidate failed its smoke test — NOT promoted." >&2
        echo "$SERVICE still serves the previous revision; nobody saw this one." >&2
        echo "Logs:  gcloud run services logs read $SERVICE --project $PROJECT --region $REGION" >&2
        echo "Clean: gcloud run services update-traffic $SERVICE --project $PROJECT --region $REGION --remove-tags candidate" >&2
        exit 1
    fi
    echo
    echo "Candidate healthy — promoting to 100% traffic"
    gcloud run services update-traffic "$SERVICE" --project "$PROJECT" \
        --region "$REGION" --to-latest
    # Drop the tag: it pins the revision's image against registry cleanup and
    # would otherwise point at an ever-older revision.
    gcloud run services update-traffic "$SERVICE" --project "$PROJECT" \
        --region "$REGION" --remove-tags candidate >/dev/null
fi

# The Cloud Run job behind the Today page's market read (infra/cron.tf) runs
# this same image, started by Cloud Scheduler each morning: move it to the
# image just promoted, and to the secret version when this deploy pinned
# one, so the read never runs a build behind the service. Staging has no job.
JOB="${STOCKS_GCP_JOB:-topstocks-cron}"
if [ "$ENV" = prod ] && gcloud run jobs describe "$JOB" --project "$PROJECT" \
        --region "$REGION" --format 'value(name)' >/dev/null 2>&1; then
    IMAGE="$(gcloud run revisions describe "$REVISION" --project "$PROJECT" \
        --region "$REGION" --format 'value(spec.containers[0].image)')"
    JOB_ARGS=(run jobs update "$JOB" --project "$PROJECT" --region "$REGION" \
        --image "$IMAGE")
    if [ -n "$SECRET" ]; then
        JOB_ARGS+=(--update-secrets "STOCKS_SECRETS_TOML=$SECRET")
        if legacy_secret jobs describe "$JOB"; then
            JOB_ARGS+=(--remove-secrets STREAMLIT_SECRETS_TOML)
        fi
    fi
    echo
    echo "Moving job $JOB to the same image"
    gcloud "${JOB_ARGS[@]}" >/dev/null
fi

# Tell Bing (via IndexNow) which public pages this build changed, so ChatGPT
# search and Copilot, which read Bing's index, see them without waiting for a
# crawl. Best effort: a refusal there is no reason to fail a healthy deploy.
if [ "$ENV" = prod ]; then
    echo
    echo "IndexNow: pushing the pages that changed today"
    uv run --quiet stocks indexnow || echo "IndexNow push failed (deploy is fine)" >&2
fi

echo
echo "$URL"
echo "Serving: $REVISION"
echo "Verify:  curl -fsS $URL/livez && curl -fsS $URL/status"
echo "Undo:    ./scripts/rollback.sh $ENV"
