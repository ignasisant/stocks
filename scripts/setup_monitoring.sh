#!/usr/bin/env bash
# One-time step before Terraform manages Cloud Monitoring: the email channel
# the alerts go to. Everything else — the uptime check on /livez, the
# log-based metrics, the alert policies and the health dashboard, all defined
# by the JSON under infra/monitoring/ — is infra/monitoring.tf, so
# `terraform plan` shows a policy edited in the console or a JSON change not
# yet applied (OBS-13). The channel stays out of Terraform so the address
# never sits in its config or state.
#
# Usage:
#   ./scripts/setup_monitoring.sh you@example.com
#   cd infra && terraform apply -target=google_logging_metric.app \
#       -target=google_monitoring_uptime_check_config.livez \
#       -target=google_monitoring_alert_policy.app \
#       -target=google_monitoring_dashboard.app
#
# Idempotent: the channel is looked up by display name first.
#
# Requires: gcloud authenticated on the project (gcloud auth login), with the
# Monitoring Editor role. STOCKS_GCP_PROJECT overrides the project.
set -euo pipefail

PROJECT="${STOCKS_GCP_PROJECT:-topstocks-507209}"
EMAIL="${1:-}"
[ -n "$EMAIL" ] || { echo "usage: $0 <alert-email>" >&2; exit 1; }

CHANNEL="$(gcloud beta monitoring channels list --project "$PROJECT" \
    --filter "displayName='stocks-alerts' AND type='email'" \
    --format 'value(name)' | head -1)"
if [ -z "$CHANNEL" ]; then
    CHANNEL="$(gcloud beta monitoring channels create --project "$PROJECT" \
        --display-name "stocks-alerts" --type email \
        --channel-labels "email_address=$EMAIL" --format 'value(name)')"
    echo "created channel: $CHANNEL"
else
    echo "channel exists: $CHANNEL"
fi

echo
echo "Next: terraform apply in infra/ (see the usage above)."
