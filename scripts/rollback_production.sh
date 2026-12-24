#!/usr/bin/env bash
set -euo pipefail

target_tag="${1:-}"
backup_file="${2:-}"

if [[ -z "$target_tag" || -z "$backup_file" || ! -f "$backup_file" ]]; then
  echo "Usage: CAMPUS_CONFIRM_ROLLBACK=ROLLBACK $0 <release-tag> /absolute/path/to/backup.sql.gz" >&2
  exit 2
fi

if [[ "${CAMPUS_CONFIRM_ROLLBACK:-}" != "ROLLBACK" ]]; then
  echo "Production rollback replaces current code and database with ${target_tag}." >&2
  echo "Set CAMPUS_CONFIRM_ROLLBACK=ROLLBACK after human approval." >&2
  exit 2
fi

if ! git rev-parse -q --verify "refs/tags/${target_tag}" >/dev/null; then
  echo "Git tag '${target_tag}' not found locally. Fetch tags first." >&2
  exit 2
fi

if [[ -n "$(git status --porcelain --untracked-files=no)" ]]; then
  echo "Rollback requires a clean checkout." >&2
  exit 2
fi
gzip -t "$backup_file"

# Validate the target layout before stopping services or touching the database.
target_override=deploy/compose.prod.yaml
if ! git cat-file -e "refs/tags/${target_tag}:$target_override" 2>/dev/null; then
  target_override=compose.prod.yaml
fi
git cat-file -e "refs/tags/${target_tag}:$target_override"
compose=(docker compose -f compose.yaml -f deploy/compose.prod.yaml)

echo "[1/4] Stopping application services before rollback..."
"${compose[@]}" stop api worker resource

echo "[2/4] Restoring PostgreSQL backup ${backup_file}..."
CAMPUS_RESTORE_ONLY=true CAMPUS_CONFIRM_DATABASE_RESTORE=RESTORE bash "$(dirname "$0")/restore_postgres_backup.sh" "$backup_file"

echo "[3/4] Checking out approved tag ${target_tag} and rebuilding containers..."
git checkout --detach "refs/tags/${target_tag}"
compose=(docker compose -f compose.yaml -f "$target_override")
export APP_REVISION="$(git rev-parse HEAD)"
"${compose[@]}" up --detach --build --remove-orphans

echo "[4/4] Verifying API health after rollback..."
for _attempt in $(seq 1 60); do
  if "${compose[@]}" exec -T api python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=3)"; then
    echo "Rollback to ${target_tag} succeeded and API is healthy."
    exit 0
  fi
  sleep 2
done

"${compose[@]}" logs api
echo "Rollback health check failed." >&2
exit 1
