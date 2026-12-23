#!/usr/bin/env bash
# Reproducible installation & configuration helper for the optional DSH plugin.
# Usage:
#   ./optional-agent/dsh-campus-resource/install-dsh-plugin.sh --dry-run
#   CAMPUS_API_BASE_URL=http://127.0.0.1:8000 CAMPUS_API_TOKEN=... \
#     ./optional-agent/dsh-campus-resource/install-dsh-plugin.sh --profile campus-demo

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROFILE="campus-demo"
DRY_RUN="false"

while [[ $# -gt 0 ]]; do
  case "$1" in
    --profile)
      PROFILE="${2:?missing profile name}"
      shift 2
      ;;
    --dry-run)
      DRY_RUN="true"
      shift
      ;;
    *)
      echo "Unknown option: $1" >&2
      exit 2
      ;;
  esac
done

echo "[dsh-install] Verifying bundle source and contract tests in ${SCRIPT_DIR}"
node --check "${SCRIPT_DIR}/index.js"
node --check "${SCRIPT_DIR}/tools.js"
node --check "${SCRIPT_DIR}/smoke-check.mjs"
node --test "${SCRIPT_DIR}/contract.test.mjs"
npm pack --dry-run "${SCRIPT_DIR}" >/dev/null

if [[ "${DRY_RUN}" == "true" ]]; then
  echo "[dsh-install] Dry-run succeeded: bundle files, cordis.patch.yml, and contracts verified."
  echo "[dsh-install] Next step on a DSH-enabled host:"
  echo "  dsh plugin --profile ${PROFILE} add \"${SCRIPT_DIR}\""
  echo "  CAMPUS_API_BASE_URL=https://<campus-host> CAMPUS_API_TOKEN=<student-token> dsh --profile ${PROFILE}"
  exit 0
fi

if ! command -v dsh >/dev/null 2>&1; then
  echo "[dsh-install] Error: 'dsh' CLI is not installed in PATH on this machine." >&2
  echo "[dsh-install] Install the course DSH runtime first, or re-run with --dry-run." >&2
  exit 1
fi

echo "[dsh-install] Installing local plugin bundle into DSH profile '${PROFILE}'..."
dsh plugin --profile "${PROFILE}" add "${SCRIPT_DIR}"

if [[ -n "${CAMPUS_API_BASE_URL:-}" && -n "${CAMPUS_API_TOKEN:-}" ]]; then
  echo "[dsh-install] Running public-API contract smoke check against ${CAMPUS_API_BASE_URL}..."
  SMOKE_BASE_URL="${CAMPUS_API_BASE_URL}" node "${SCRIPT_DIR}/smoke-check.mjs"
else
  echo "[dsh-install] Plugin installed into profile '${PROFILE}'."
  echo "[dsh-install] Export CAMPUS_API_BASE_URL and CAMPUS_API_TOKEN (student-scoped, never commit) before launching DSH."
fi
