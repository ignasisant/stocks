# --- Cloud Monitoring: what watches the service ----------------------------------
#
# The JSON under monitoring/ stays the one definition (tests/test_monitoring.py
# checks every event a filter names is still logged); this file only feeds it
# to the provider, so `terraform plan` shows a policy edited in the console or
# a JSON change not yet applied, which the old create-if-missing script could
# not. __SERVICE__ becomes the watched service's name, as the script did.
#
# Nothing here adds a condition: the eight policies are the ones that already
# ran (OBS-07 keeps new ones out, each condition is billed). Dashboards, the
# uptime check at this period and log-based metrics this small are free.
#
# The email channel is the one setup_monitoring.sh creates (the address stays
# out of the config); its alerts go there.

data "google_monitoring_notification_channel" "alerts" {
  project      = var.gcp_project
  display_name = "stocks-alerts"
  type         = "email"
}

locals {
  monitoring_dir = "${path.module}/monitoring"

  monitoring_policies = {
    for f in fileset(local.monitoring_dir, "policy-*.json") :
    trimsuffix(trimprefix(f, "policy-"), ".json") => jsondecode(replace(
      file("${local.monitoring_dir}/${f}"), "__SERVICE__", var.cloud_run_service
    ))
  }

  monitoring_metrics = {
    for f in fileset("${local.monitoring_dir}/metrics", "*.json") :
    trimsuffix(f, ".json") => jsondecode(replace(
      file("${local.monitoring_dir}/metrics/${f}"), "__SERVICE__", var.cloud_run_service
    ))
  }

  monitoring_dashboards = {
    for f in fileset("${local.monitoring_dir}/dashboards", "*.json") :
    trimsuffix(f, ".json") => replace(
      file("${local.monitoring_dir}/dashboards/${f}"), "__SERVICE__", var.cloud_run_service
    )
  }
}

resource "google_logging_metric" "app" {
  for_each = local.monitoring_metrics

  project          = var.gcp_project
  name             = each.value.name
  description      = try(each.value.description, null)
  filter           = each.value.filter
  label_extractors = try(each.value.labelExtractors, null)

  metric_descriptor {
    metric_kind = each.value.metricDescriptor.metricKind
    value_type  = each.value.metricDescriptor.valueType
    unit        = try(each.value.metricDescriptor.unit, null)

    dynamic "labels" {
      for_each = try(each.value.metricDescriptor.labels, [])
      content {
        key         = labels.value.key
        value_type  = try(labels.value.valueType, null)
        description = try(labels.value.description, null)
      }
    }
  }
}

# /livez, not /healthz: Google's frontend answers /healthz itself with a 404
# before the request reaches Cloud Run.
resource "google_monitoring_uptime_check_config" "livez" {
  project      = var.gcp_project
  display_name = "stocks-healthz"
  period       = "300s"
  timeout      = "10s"
  checker_type = "STATIC_IP_CHECKERS"

  http_check {
    path           = "/livez"
    port           = 443
    use_ssl        = true
    request_method = "GET"
  }

  monitored_resource {
    type = "uptime_url"
    labels = {
      project_id = var.gcp_project
      host       = trimprefix(data.google_cloud_run_v2_service.app.uri, "https://")
    }
  }
}

resource "google_monitoring_alert_policy" "app" {
  for_each = local.monitoring_policies

  project               = var.gcp_project
  display_name          = each.value.displayName
  combiner              = each.value.combiner
  notification_channels = [data.google_monitoring_notification_channel.alerts.name]

  documentation {
    content   = each.value.documentation.content
    mime_type = try(each.value.documentation.mimeType, "text/markdown")
    subject   = try(each.value.documentation.subject, null)
  }

  dynamic "conditions" {
    for_each = each.value.conditions
    content {
      display_name = conditions.value.displayName

      dynamic "condition_matched_log" {
        for_each = can(conditions.value.conditionMatchedLog) ? [conditions.value.conditionMatchedLog] : []
        content {
          filter           = condition_matched_log.value.filter
          label_extractors = try(condition_matched_log.value.labelExtractors, null)
        }
      }

      dynamic "condition_threshold" {
        for_each = can(conditions.value.conditionThreshold) ? [conditions.value.conditionThreshold] : []
        content {
          filter          = condition_threshold.value.filter
          comparison      = condition_threshold.value.comparison
          threshold_value = condition_threshold.value.thresholdValue
          duration        = condition_threshold.value.duration

          dynamic "aggregations" {
            for_each = try(condition_threshold.value.aggregations, [])
            content {
              alignment_period     = try(aggregations.value.alignmentPeriod, null)
              per_series_aligner   = try(aggregations.value.perSeriesAligner, null)
              cross_series_reducer = try(aggregations.value.crossSeriesReducer, null)
            }
          }

          dynamic "trigger" {
            for_each = can(condition_threshold.value.trigger) ? [condition_threshold.value.trigger] : []
            content {
              count = try(trigger.value.count, null)
            }
          }
        }
      }
    }
  }

  alert_strategy {
    auto_close = try(each.value.alertStrategy.autoClose, null)

    dynamic "notification_rate_limit" {
      for_each = can(each.value.alertStrategy.notificationRateLimit) ? [each.value.alertStrategy.notificationRateLimit] : []
      content {
        period = notification_rate_limit.value.period
      }
    }
  }

  # A rate policy counts a log-based metric: it has to exist first.
  depends_on = [google_logging_metric.app]
}

resource "google_monitoring_dashboard" "app" {
  for_each = local.monitoring_dashboards

  project        = var.gcp_project
  dashboard_json = each.value
}
