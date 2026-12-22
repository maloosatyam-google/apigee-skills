#!/usr/bin/env bash
# Install the Apigee X skills, rules, and subagents into an AI agent / IDE environment.
#
# Local checkout usage:
#   ./install.sh                      # Antigravity global plugin: ~/.gemini/config/plugins/apigee-skills (symlink)
#   ./install.sh --project DIR        # Antigravity / .agents workspace: DIR/.agents/{skills,rules,agents} (copy)
#   ./install.sh --claude DIR         # Claude Code: DIR/.claude/{skills,rules,agents} (use ~ for user scope)
#   ./install.sh --copilot DIR        # GitHub Copilot: DIR/.github/{skills,instructions,agents} (or ~/.copilot when DIR=~)
#   ./install.sh --gemini DIR         # Gemini CLI: DIR/.gemini/{skills,rules,agents} (use ~ for user scope)
#   ./install.sh --codex DIR          # OpenAI Codex / Cursor: DIR/.agents/skills (use ~ for user scope)
#   ./install.sh --target DIR         # Custom target: copy skills/* directly into DIR/<skill-name>
#
# One-liner remote install (auto-clones into ~/.apigee-skills and enables daily auto-updates):
#   curl -fsSL https://raw.githubusercontent.com/maloosatyam-google/apigee-skills/main/install.sh | bash -s -- --auto-update
#
# Options:
#   --link                  Symlink skills & rules to this checkout (instant updates on git pull)
#   --copy                  Copy files instead of symlinking (even for global Antigravity plugin)
#   --force                 Overwrite existing installed files/symlinks
#   --auto-update           Schedule a daily local `git pull --ff-only` + IDE target refresh (launchd on macOS, cron on Linux)
#   --update-hour HOUR      Hour of day (0-23, default: 9) for daily --auto-update (runs at HOUR:30 + login)
#   --update                Pull latest changes now and refresh all registered IDE targets
#   --disable-auto-update   Remove the scheduled daily auto-update job
#   --repo-dir DIR          Checkout location when running via curl bootstrap (default: ~/.apigee-skills)
#   --repo-url URL          Git remote URL for curl bootstrap
set -euo pipefail

DEFAULT_REPO_URL="https://github.com/maloosatyam-google/apigee-skills.git"
DEFAULT_REPO_DIR="${APIGEE_SKILLS_HOME:-$HOME/.apigee-skills}"
STATE_DIR="${APIGEE_SKILLS_STATE_DIR:-$HOME/.config/apigee-skills}"
LAUNCHD_LABEL="com.apigee-skills.autoupdate"

# Detect whether we are running from a local checkout or piped via curl | bash
ORIG_ARGS=("$@")
SCRIPT_PATH="${BASH_SOURCE[0]:-}"
REPO=""
if [[ -n "$SCRIPT_PATH" && -f "$SCRIPT_PATH" ]]; then
  CANDIDATE_REPO="$(cd "$(dirname "$SCRIPT_PATH")" && pwd)"
  if [[ -f "$CANDIDATE_REPO/skills/apigee-proxy-builder/SKILL.md" ]]; then
    REPO="$CANDIDATE_REPO"
  fi
fi

# Pre-scan --repo-dir / --repo-url when bootstrapping remotely
REPO_DIR="$DEFAULT_REPO_DIR"
REPO_URL="$DEFAULT_REPO_URL"
i=0
while [[ $i -lt ${#ORIG_ARGS[@]} ]]; do
  case "${ORIG_ARGS[$i]}" in
    --repo-dir) REPO_DIR="${ORIG_ARGS[$((i+1))]}"; i=$((i+2)) ;;
    --repo-url) REPO_URL="${ORIG_ARGS[$((i+1))]}"; i=$((i+2)) ;;
    *)          i=$((i+1)) ;;
  esac
done

if [[ -z "$REPO" ]]; then
  if [[ -d "$REPO_DIR/.git" ]]; then
    echo "Updating existing checkout at $REPO_DIR..."
    if [[ -z "$(git -C "$REPO_DIR" status --porcelain)" ]]; then
      git -C "$REPO_DIR" pull --ff-only --quiet || true
    fi
  else
    echo "Cloning apigee-skills into $REPO_DIR..."
    mkdir -p "$(dirname "$REPO_DIR")"
    git clone --depth=1 "$REPO_URL" "$REPO_DIR"
  fi
  exec bash "$REPO_DIR/install.sh" "${ORIG_ARGS[@]}"
fi

MODE=plugin
DEST=""
COPY=false
LINK=false
FORCE=false
AUTO_UPDATE=false
DISABLE_AUTO_UPDATE=false
RUN_UPDATE_NOW=false
REGISTER_TARGET=true
UPDATE_HOUR=9

while [[ $# -gt 0 ]]; do
  case "$1" in
    --antigravity|--plugin) MODE=plugin ;;
    --project|--agents)     MODE=project; DEST="$2"; shift ;;
    --claude)               MODE=claude;  DEST="$2"; shift ;;
    --copilot)              MODE=copilot; DEST="$2"; shift ;;
    --gemini)               MODE=gemini;  DEST="$2"; shift ;;
    --codex|--cursor)       MODE=codex;   DEST="$2"; shift ;;
    --target)               MODE=target;  DEST="$2"; shift ;;
    --link)                 LINK=true; COPY=false ;;
    --copy)                 COPY=true; LINK=false ;;
    --force)                FORCE=true ;;
    --auto-update)          AUTO_UPDATE=true ;;
    --update-hour)          UPDATE_HOUR="$2"; shift ;;
    --update)               RUN_UPDATE_NOW=true ;;
    --disable-auto-update)  DISABLE_AUTO_UPDATE=true ;;
    --no-register)          REGISTER_TARGET=false ;;
    --repo-dir)             shift ;;
    --repo-url)             shift ;;
    -h|--help)              sed -n '2,24p' "$0"; exit 0 ;;
    *) echo "unknown arg $1" >&2; exit 1 ;;
  esac
  shift
done

if ! [[ "$UPDATE_HOUR" =~ ^[0-9]+$ ]] || (( UPDATE_HOUR < 0 || UPDATE_HOUR > 23 )); then
  echo "Error: --update-hour must be an integer between 0 and 23 (got '$UPDATE_HOUR')" >&2
  exit 1
fi

install_auto_update() {
  local updater="$REPO/scripts/update_skills.sh"
  local log_file="$STATE_DIR/autoupdate.log"
  mkdir -p "$STATE_DIR"
  chmod +x "$updater" 2>/dev/null || true

  if [[ "$(uname -s)" == "Darwin" ]]; then
    local plist_dir="$HOME/Library/LaunchAgents"
    local plist="$plist_dir/${LAUNCHD_LABEL}.plist"
    mkdir -p "$plist_dir"
    cat > "$plist" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key>
  <string>${LAUNCHD_LABEL}</string>
  <key>ProgramArguments</key>
  <array>
    <string>/bin/bash</string>
    <string>${updater}</string>
    <string>--repo</string>
    <string>${REPO}</string>
  </array>
  <key>EnvironmentVariables</key>
  <dict>
    <key>PATH</key>
    <string>/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin</string>
    <key>APIGEE_SKILLS_STATE_DIR</key>
    <string>${STATE_DIR}</string>
  </dict>
  <key>RunAtLoad</key>
  <true/>
  <key>StartCalendarInterval</key>
  <dict>
    <key>Hour</key>
    <integer>${UPDATE_HOUR}</integer>
    <key>Minute</key>
    <integer>30</integer>
  </dict>
  <key>StandardOutPath</key>
  <string>${log_file}</string>
  <key>StandardErrorPath</key>
  <string>${log_file}</string>
</dict>
</plist>
EOF
    if [[ "${APIGEE_SKILLS_NO_SCHEDULER_EXEC:-0}" != "1" ]] && command -v launchctl >/dev/null 2>&1; then
      local uid
      uid="$(id -u)"
      launchctl bootout "gui/${uid}" "$plist" >/dev/null 2>&1 || true
      launchctl bootstrap "gui/${uid}" "$plist" >/dev/null 2>&1 || launchctl load -w "$plist" >/dev/null 2>&1 || true
    fi
    echo "enabled daily auto-update (macOS launchd: $plist, daily at $(printf '%02d:30' "$UPDATE_HOUR") + login)"
  else
    local cron_cmd="30 ${UPDATE_HOUR} * * * APIGEE_SKILLS_STATE_DIR=\"${STATE_DIR}\" /bin/bash \"${updater}\" --repo \"${REPO}\" >> \"${log_file}\" 2>&1 # ${LAUNCHD_LABEL}"
    if [[ "${APIGEE_SKILLS_NO_SCHEDULER_EXEC:-0}" != "1" ]] && command -v crontab >/dev/null 2>&1; then
      local existing
      existing="$(crontab -l 2>/dev/null | grep -v "${LAUNCHD_LABEL}" || true)"
      printf '%s\n%s\n' "$existing" "$cron_cmd" | sed '/^$/d' | crontab -
      echo "enabled daily auto-update (cron: daily at $(printf '%02d:30' "$UPDATE_HOUR"))"
    else
      printf '%s\n' "$cron_cmd" > "$STATE_DIR/autoupdate.cron"
      echo "wrote cron schedule to $STATE_DIR/autoupdate.cron (install with crontab)"
    fi
  fi
}

disable_auto_update() {
  if [[ "$(uname -s)" == "Darwin" ]]; then
    local plist="$HOME/Library/LaunchAgents/${LAUNCHD_LABEL}.plist"
    if [[ "${APIGEE_SKILLS_NO_SCHEDULER_EXEC:-0}" != "1" ]] && command -v launchctl >/dev/null 2>&1; then
      local uid
      uid="$(id -u)"
      launchctl bootout "gui/${uid}" "$plist" >/dev/null 2>&1 || launchctl unload "$plist" >/dev/null 2>&1 || true
    fi
    rm -f "$plist"
    echo "disabled daily auto-update (removed $plist)"
  else
    if [[ "${APIGEE_SKILLS_NO_SCHEDULER_EXEC:-0}" != "1" ]] && command -v crontab >/dev/null 2>&1; then
      local existing
      existing="$(crontab -l 2>/dev/null | grep -v "${LAUNCHD_LABEL}" || true)"
      if [[ -n "$existing" ]]; then
        printf '%s\n' "$existing" | crontab -
      else
        crontab -r 2>/dev/null || true
      fi
    fi
    rm -f "$STATE_DIR/autoupdate.cron"
    echo "disabled daily auto-update"
  fi
}

if $DISABLE_AUTO_UPDATE; then
  disable_auto_update
  exit 0
fi

if $RUN_UPDATE_NOW; then
  exec bash "$REPO/scripts/update_skills.sh" --repo "$REPO" --force-resync
fi

prepare_dst() {
  local dst="$1"
  if [[ -e "$dst" || -L "$dst" ]]; then
    $FORCE || { echo "exists: $dst (use --force)" >&2; exit 1; }
    rm -rf "$dst"
  fi
  mkdir -p "$(dirname "$dst")"
}

put() {  # put SRC DST
  local src="$1" dst="$2"
  prepare_dst "$dst"
  if [[ ( "$MODE" == plugin && "$COPY" == false ) || "$LINK" == true ]]; then
    ln -s "$src" "$dst"
  else
    cp -R "$src" "$dst"
  fi
  echo "installed $dst"
}

put_portable_agent() {  # strip Antigravity-only tool/flag keys for Claude Code & GitHub Copilot
  local src="$1" dst="$2"
  prepare_dst "$dst"
  awk '
    NR==1 && $0=="---" { in_fm=1; print; next }
    in_fm && $0=="---" { in_fm=0; skip_list=0; print; next }
    in_fm {
      if ($0 ~ /^(tools|mainAgent|subagent):/) { skip_list=($0 ~ /^tools:/); next }
      if (skip_list && $0 ~ /^[[:space:]]+-/) { next }
      skip_list=0
    }
    { print }
  ' "$src" > "$dst"
  echo "installed $dst"
}

subroot() {  # subroot BASE DOTDIR -> avoids BASE/.claude/.claude when user passes ~/.claude
  local base="${1%/}" dot="$2"
  if [[ "$(basename "$base")" == "$dot" ]]; then echo "$base"; else echo "$base/$dot"; fi
}

register_target() {
  $REGISTER_TARGET || return 0
  local style="copy"
  if [[ ( "$MODE" == plugin && "$COPY" == false ) || "$LINK" == true ]]; then
    style="link"
  fi
  local abs_dest="$DEST"
  if [[ -n "$abs_dest" && -d "$abs_dest" ]]; then
    abs_dest="$(cd "$abs_dest" && pwd)"
  fi
  mkdir -p "$STATE_DIR"
  local tf="$STATE_DIR/targets.tsv"
  local entry="${MODE}"$'\t'"${abs_dest}"$'\t'"${style}"
  local tmp="${tf}.tmp.$$"
  if [[ -f "$tf" ]]; then
    awk -F'\t' -v m="$MODE" -v d="$abs_dest" '!( $1 == m && $2 == d )' "$tf" > "$tmp"
  else
    : > "$tmp"
  fi
  printf '%s\n' "$entry" >> "$tmp"
  mv "$tmp" "$tf"
}

case "$MODE" in
  plugin)
    put "$REPO" "$HOME/.gemini/config/plugins/apigee-skills" ;;
  project)
    ROOT="$(subroot "$DEST" ".agents")"
    for s in "$REPO"/skills/*/; do put "${s%/}" "$ROOT/skills/$(basename "$s")"; done
    for r in "$REPO"/rules/*.md; do put "$r" "$ROOT/rules/$(basename "$r")"; done
    for a in "$REPO"/agents/*.md; do put "$a" "$ROOT/agents/$(basename "$a")"; done ;;
  claude)
    ROOT="$(subroot "$DEST" ".claude")"
    for s in "$REPO"/skills/*/; do put "${s%/}" "$ROOT/skills/$(basename "$s")"; done
    for r in "$REPO"/rules/*.md; do put "$r" "$ROOT/rules/$(basename "$r")"; done
    for a in "$REPO"/agents/*.md; do put_portable_agent "$a" "$ROOT/agents/$(basename "$a")"; done ;;
  copilot)
    if [[ "${DEST%/}" == "${HOME%/}" || "$(basename "${DEST%/}")" == ".copilot" ]]; then
      ROOT="$(subroot "$DEST" ".copilot")"
      for s in "$REPO"/skills/*/; do put "${s%/}" "$ROOT/skills/$(basename "$s")"; done
      for a in "$REPO"/agents/*.md; do
        put_portable_agent "$a" "$ROOT/agents/$(basename "$a" .md).agent.md"
      done
    else
      ROOT="$(subroot "$DEST" ".github")"
      for s in "$REPO"/skills/*/; do put "${s%/}" "$ROOT/skills/$(basename "$s")"; done
      for r in "$REPO"/rules/*.md; do
        put "$r" "$ROOT/instructions/$(basename "$r" .md).instructions.md"
      done
      for a in "$REPO"/agents/*.md; do
        put_portable_agent "$a" "$ROOT/agents/$(basename "$a" .md).agent.md"
      done
    fi ;;
  gemini)
    ROOT="$(subroot "$DEST" ".gemini")"
    for s in "$REPO"/skills/*/; do put "${s%/}" "$ROOT/skills/$(basename "$s")"; done
    for r in "$REPO"/rules/*.md; do put "$r" "$ROOT/rules/$(basename "$r")"; done
    for a in "$REPO"/agents/*.md; do put "$a" "$ROOT/agents/$(basename "$a")"; done ;;
  codex)
    ROOT="$(subroot "$DEST" ".agents")"
    for s in "$REPO"/skills/*/; do put "${s%/}" "$ROOT/skills/$(basename "$s")"; done ;;
  target)
    for s in "$REPO"/skills/*/; do put "${s%/}" "$DEST/$(basename "$s")"; done ;;
esac

register_target
$AUTO_UPDATE && install_auto_update

echo "Done. Skills: $(ls "$REPO/skills" | tr '\n' ' ')"
