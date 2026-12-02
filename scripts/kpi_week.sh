#!/usr/bin/env bash
# Weekly KPI sheet: the numbers docs/KPI.md asks for, straight from the prod logs.
# usage: ./scripts/kpi_week.sh [window]   (default 7d)
set -euo pipefail
cd "$(dirname "$0")/.."
SINCE="${1:-7d}"
# The logs commands read 200 entries by default: a week of health needs all.
LIMIT=50000

echo "== Embudo: vistas -> entradas -> altas -> primer import, por día y por fuente =="
uv run stocks logs funnel --since "$SINCE"
echo
echo "== Uso por día: cuentas, visitantes, chat, importaciones, feedback =="
uv run stocks logs usage --since "$SINCE"
echo
echo "== Instalaciones en pantalla de inicio =="
uv run stocks logs installs --since "$SINCE"
echo
echo "== Cuentas registradas (altas y último acceso) =="
uv run stocks users
echo
echo "== Salud: errores (cada línea ERROR avisa por email), por evento =="
uv run stocks logs stats --limit "$LIMIT" --level ERROR --since "$SINCE"
echo
echo "== Salud: avisos por evento (lo que no avisa pero se repite) =="
uv run stocks logs stats --limit "$LIMIT" --level WARNING --since "$SINCE"
echo
echo "== Salud: latencia por ruta (p50/p90/p95) y peticiones de más de 10 s =="
uv run stocks logs stats --limit "$LIMIT" --http --since "$SINCE"
echo
# Cloud Logging keeps 30 days: the week's logs go to data/logs/ (gitignored,
# carries account slugs) so a later sheet can read them with --file.
echo "== Copia de la semana (los logs de GCP caducan a los 30 días) =="
STAMP="$(date -u +%Y-%m-%d)"
uv run stocks logs export --limit "$LIMIT" --since "$SINCE" --out "data/logs/week-$STAMP-app.jsonl"
uv run stocks logs export --limit "$LIMIT" --http --since "$SINCE" --out "data/logs/week-$STAMP-http.jsonl"
