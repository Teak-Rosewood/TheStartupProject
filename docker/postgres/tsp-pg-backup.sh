#!/bin/bash
# Backup sidecar. Creates the pgBackRest stanza, then: a full backup if none exists, otherwise one
# backup per UTC day after 02:00 (full on Sunday, differential other days). Publishes backup age
# to CloudWatch every cycle so a silent failure raises an alarm. Configure through PGBACKREST_* env.
set -uo pipefail

export PGHOST=/var/run/postgresql
until pg_isready -q; do sleep 2; done
until pgbackrest stanza-create; do echo "stanza-create failed, retrying"; sleep 10; done

while true; do
  info=$(pgbackrest info --output=json 2>/dev/null || echo '[]')
  type=$(printf '%s' "$info" | python3 /usr/local/bin/tsp-pg-due.py)
  if [ -n "$type" ]; then
    pgbackrest backup --type="$type" || echo "backup ($type) failed"
    info=$(pgbackrest info --output=json 2>/dev/null || echo '[]')
  fi
  printf '%s' "$info" | python3 /usr/local/bin/tsp-pg-metrics.py || true
  sleep 600
done
