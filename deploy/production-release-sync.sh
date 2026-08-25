#!/usr/bin/env bash
set -euo pipefail

# Run on the production host only after extracting a reviewed release to STAGE.
# This helper never invokes Docker and never touches neighboring services.
MODE="${1:-}"
STAGE="${2:-}"
TARGET="/opt/job-radar-beta"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
FILTER="$ROOT/deploy/production-sync-filter.rules"

if [[ "$MODE" != "dry-run" && "$MODE" != "apply" ]]; then
  echo "usage: production-release-sync.sh dry-run|apply /absolute/staging/job-radar-beta" >&2
  exit 2
fi
if [[ "$STAGE" != /* || ! -d "$STAGE" || ! -f "$STAGE/scripts/release_tree_digest.py" ]]; then
  echo "refused: explicit absolute staging release is required" >&2
  exit 2
fi
if [[ ! "${JOBRADAR_RELEASE_TREE_SHA256:-}" =~ ^[0-9a-f]{64}$ ]]; then
  echo "refused: JOBRADAR_RELEASE_TREE_SHA256 pin is required" >&2
  exit 2
fi
ACTUAL="$(python3 "$STAGE/scripts/release_tree_digest.py" --root "$STAGE" | python3 -c 'import json,sys; print(json.load(sys.stdin)["release_tree_sha256"])')"
[[ "$ACTUAL" == "$JOBRADAR_RELEASE_TREE_SHA256" ]] || {
  echo "refused: staging release digest mismatch" >&2; exit 2;
}

COMMON=(-a --checksum --delete --no-owner --no-group --omit-dir-times --filter="merge $FILTER")
if [[ "$MODE" == "dry-run" ]]; then
  exec rsync "${COMMON[@]}" --dry-run --itemize-changes "$STAGE/" "$TARGET/"
fi
[[ "${JOBRADAR_MAINTENANCE_WINDOW_CONFIRMED:-}" == "1" ]] || {
  echo "refused: maintenance confirmation is required" >&2; exit 2;
}
[[ "${JOBRADAR_SYNC_DRY_RUN_REVIEWED:-}" == "1" ]] || {
  echo "refused: reviewed dry-run confirmation is required" >&2; exit 2;
}
exec rsync "${COMMON[@]}" "$STAGE/" "$TARGET/"
