terraform {
  required_version = ">= 1.6"

  required_providers {
    cloudflare = {
      source  = "cloudflare/cloudflare"
      version = "~> 5.0"
    }
    github = {
      source  = "integrations/github"
      version = "~> 6.0"
    }
    google = {
      source  = "hashicorp/google"
      version = "~> 8.0"
    }
  }
}

provider "cloudflare" {
  api_token = var.cloudflare_api_token
}

provider "github" {
  token = var.github_token
  owner = var.github_owner
}

# No credentials in variables: Application Default Credentials, or
# GOOGLE_OAUTH_ACCESS_TOKEN from `gcloud auth print-access-token` (README).
provider "google" {
  project = var.gcp_project
  region  = var.gcp_region
}

# --- Cloudflare R2: persistent storage behind stocks.storage ------------------
#
# Container filesystems are ephemeral (rebuilds/redeploys wipe them); user
# data dirs are synced to this bucket (see src/stocks/storage.py). The same bucket is read by the
# notifications cron in .github/workflows/notify.yml.
#
# Existing bucket? Import instead of recreating (jurisdiction segment required):
#   terraform import cloudflare_r2_bucket.stocks <account_id>/<bucket_name>/default

resource "cloudflare_r2_bucket" "stocks" {
  account_id = var.cloudflare_account_id
  name       = var.r2_bucket_name
  location   = var.r2_location
}

# The snapshots (src/stocks/backup.py) share the bucket and the token with the
# live data, so a leaked token could delete both. A lock no S3 key can lift
# keeps every snapshot for LOCKED_DAYS: nothing deletes or overwrites one
# younger than that, the app's token included. Only the stamped trees
# ("backups/2026-…/"), not the markers beside them, which every run rewrites.
# Prune keeps 30 daily stamps, so it only ever reaches ones past the lock;
# tests/test_backup.py pins both numbers to backup.py.
resource "cloudflare_r2_bucket_lock" "snapshots" {
  account_id  = var.cloudflare_account_id
  bucket_name = cloudflare_r2_bucket.stocks.name
  rules = [{
    id      = "snapshots-21d"
    enabled = true
    prefix  = "backups/2"
    condition = {
      type            = "Age"
      max_age_seconds = 1814400 # 21 days
    }
  }]
}

# --- R2 S3 credentials: account token scoped to the bucket --------------------
#
# Cloudflare derives S3-compatible credentials from an API token:
#   access_key_id     = token id
#   secret_access_key = sha256(token value)
# so the dashboard "Manage R2 API Tokens" step is not needed. The provider
# credential (var.cloudflare_api_token) must carry "Account API Tokens: Edit"
# on top of R2 edit for this resource to be creatable.

resource "cloudflare_account_token" "r2" {
  account_id = var.cloudflare_account_id
  name       = "stocks-r2-${cloudflare_r2_bucket.stocks.name}"

  policies = [{
    effect = "allow"
    permission_groups = [{
      # "Workers R2 Storage Bucket Item Write" — object read/write, this bucket only.
      id = "2efd5506f9c8494dacb1fa10a3e7d5b6"
    }]
    resources = jsonencode({
      "com.cloudflare.edge.r2.bucket.${var.cloudflare_account_id}_default_${cloudflare_r2_bucket.stocks.name}" = "*"
    })
  }]
}

locals {
  r2_access_key_id     = cloudflare_account_token.r2.id
  r2_secret_access_key = sha256(cloudflare_account_token.r2.value)
}

# --- GitHub Actions secrets for the notifications workflow --------------------
#
# Mirrors scripts/setup_notify_secrets.sh: required storage/push secrets
# plus optional LLM keys. Empty optional values are skipped (not created),
# matching the script's "skipped (empty)" behavior — notify.yml treats them
# as optional. APP_PUBLIC_URL + API_TOKEN also feed warm.yml, the manual
# fallback of the price warm-up (its schedule is Cloud Scheduler's, cron.tf).

locals {
  required_secrets = {
    STOCKS_STORAGE_ENDPOINT_URL      = "https://${var.cloudflare_account_id}.r2.cloudflarestorage.com"
    STOCKS_STORAGE_BUCKET            = cloudflare_r2_bucket.stocks.name
    STOCKS_STORAGE_ACCESS_KEY_ID     = local.r2_access_key_id
    STOCKS_STORAGE_SECRET_ACCESS_KEY = local.r2_secret_access_key
    WEBPUSH_PRIVATE_KEY              = var.webpush_private_key
  }

  optional_secrets = {
    APP_PUBLIC_URL      = var.app_public_url
    API_TOKEN           = var.api_token
    CHAT_ENC_KEY        = var.chat_enc_key
    FREE_LLM_GROQ       = var.free_llm_groq
    FREE_LLM_CEREBRAS   = var.free_llm_cerebras
    FREE_LLM_OPENROUTER = var.free_llm_openrouter
  }

  actions_secrets = merge(
    local.required_secrets,
    { for k, v in local.optional_secrets : k => v if v != "" },
  )
}

resource "github_actions_secret" "notify" {
  # Values derived from sensitive vars mark the whole map sensitive, which
  # for_each rejects (instance keys would leak). Keys here are just secret
  # names; plaintext_value is still masked by the provider's own sensitive
  # schema. Requires TF >= 1.7 (nonsensitive() no longer errors on
  # already-plain values).
  for_each    = nonsensitive(local.actions_secrets)
  repository  = var.github_repo
  secret_name = each.key
  value       = each.value
}
