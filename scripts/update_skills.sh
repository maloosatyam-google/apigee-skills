#!/usr/bin/env bash
# Safely pull the latest apigee-skills from origin and refresh any registered IDE installs.
#
# Usage:
#   ./scripts/update_skills.sh [--repo DIR] [--branch main] [--force-resync] [--quiet]
#
# Safety guarantees:
#   - Never overwrites local edits: skips git pull if the working tree has uncommitted changes
#     or if a non-tracking/feature branch is checked out.
#   - Uses `git pull --ff-only` so history is never rewritten.
#   - Re-syncs registered targets in ${APIGEE_SKILLS_STATE_DIR:-$HOME/.config/apigee-skills}/targets.tsv
#     whenever HEAD changes (or when --force-resync is passed). Symlinked targets update immediately.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO="$(cd "$SCRIPT_DIR/.." && pwd)"
BRANCH=""
FORCE_RESYNC=false
QUIET=false
STATE_DIR="${APIGEE_SKILLS_STATE_DIR:-$HOME/.config/apigee-skills}"

while [[ $# -gt 0 ]]; do
  case "$1" in
    --repo)         REPO="$2"; shift ;;
    --branch)       BRANCH="$2"; shift ;;
    --force-resync) FORCE_RESYNC=true ;;
    --quiet)        QUIET=true ;;
    -h|--help)      sed -n '2,13p' "$0"; exit 0 ;;
    *) echo "unknown arg: $1" >&2; exit 1 ;;
  esac
  shift
done

log() {
  $QUIET || echo "[apigee-skills-update] $(date '+%Y-%m-%d %H:%M:%S') $*"
}

if [[ ! -d "$REPO/.git" ]]; then
  echo "[apigee-skills-update] Not a git repository: $REPO" >&2
  exit 1
fi

cd "$REPO"

CURRENT_BRANCH="$(git symbolic-ref --short -q HEAD || true)"
if [[ -z "$CURRENT_BRANCH" ]]; then
  log "Detached HEAD in $REPO; skipping pull."
  exit 0
fi

TARGET_BRANCH="${BRANCH:-$CURRENT_BRANCH}"
if [[ "$CURRENT_BRANCH" != "$TARGET_BRANCH" ]]; then
  log "Checked out on '$CURRENT_BRANCH' (expected '$TARGET_BRANCH'); skipping pull."
  exit 0
fi

if [[ -n "$(git status --porcelain)" ]]; then
  log "Working tree has local modifications in $REPO; skipping pull to preserve local edits."
  exit 0
fi

if ! git remote get-url origin >/dev/null 2>&1; then
  log "No 'origin' remote configured in $REPO; skipping pull."
  exit 0
fi

BEFORE_SHA="$(git rev-parse HEAD)"
if ! git pull --ff-only --quiet origin "$TARGET_BRANCH"; then
  log "git pull --ff-only failed (offline or diverged branch); will retry next run."
  exit 0
fi
AFTER_SHA="$(git rev-parse HEAD)"

if [[ "$BEFORE_SHA" != "$AFTER_SHA" ]]; then
  log "Updated $REPO ($TARGET_BRANCH): ${BEFORE_SHA:0:7} -> ${AFTER_SHA:0:7}"
else
  log "Already up to date (${AFTER_SHA:0:7})."
fi

TARGETS_FILE="$STATE_DIR/targets.tsv"
if [[ -f "$TARGETS_FILE" && ( "$BEFORE_SHA" != "$AFTER_SHA" || "$FORCE_RESYNC" == true ) ]]; then
  while IFS=$'\t' read -r mode dest style; do
    [[ -z "$mode" || "$mode" == \#* ]] && continue
    args=(--no-register --force)
    case "$mode" in
      plugin)  args+=(--plugin) ;;
      project) args+=(--project "$dest") ;;
      claude)  args+=(--claude "$dest") ;;
      copilot) args+=(--copilot "$dest") ;;
      gemini)  args+=(--gemini "$dest") ;;
      codex)   args+=(--codex "$dest") ;;
      target)  args+=(--target "$dest") ;;
      *)       continue ;;
    esac
    if [[ "$style" == "link" ]]; then
      args+=(--link)
    elif [[ "$style" == "copy" ]]; then
      args+=(--copy)
    fi
    log "Refreshing target: mode=$mode dest=${dest:-global} style=$style"
    bash "$REPO/install.sh" "${args[@]}" >/dev/null
  done < "$TARGETS_FILE"
  log "Refreshed registered IDE targets."
fi
