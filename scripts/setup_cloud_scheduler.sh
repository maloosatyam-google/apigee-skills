#!/usr/bin/env bash
# Provision (or preview with --dry-run) a Google Cloud Scheduler job that triggers
# the Apigee Release Notes Skill Sync Cloud Build pipeline daily at 9:00 AM.
#
# Usage:
#   ./scripts/setup_cloud_scheduler.sh --project PROJECT_ID [options]
#
# Options:
#   --project ID             Google Cloud project ID (default: $GOOGLE_CLOUD_PROJECT)
#   --region REGION          Cloud Scheduler & Cloud Build region (default: us-central1)
#   --schedule CRON          Cron schedule (default: "0 9 * * *")
#   --time-zone TZ           IANA timezone (default: "Asia/Kolkata")
#   --job-name NAME          Cloud Scheduler job name (default: apigee-release-notes-sync)
#   --trigger-id ID          Existing Cloud Build trigger ID (if omitted, invokes builds:create on repo/branch)
#   --repo-uri URI           Git repo URI for Cloud Build (default: https://github.com/maloosatyam-google/apigee-skills.git)
#   --branch BRANCH          Git branch to sync (default: main)
#   --sa-name NAME           Service account name (default: apigee-skills-sync)
#   --github-secret NAME     Secret Manager secret containing a GitHub PAT for pushing verified updates
#   --push-mode MODE         GitHub update mode: none (default without secret), pr (default with secret), or main
#   --dry-run                Print gcloud commands without executing them
set -euo pipefail

PROJECT="${GOOGLE_CLOUD_PROJECT:-}"
REGION="us-central1"
SCHEDULE="0 9 * * *"
TIME_ZONE="Asia/Kolkata"
JOB_NAME="apigee-release-notes-sync"
TRIGGER_ID=""
REPO_URI="https://github.com/maloosatyam-google/apigee-skills.git"
BRANCH="main"
SA_NAME="apigee-skills-sync"
GITHUB_SECRET=""
PUSH_MODE=""
DRY_RUN=false

while [[ $# -gt 0 ]]; do
  case "$1" in
    --project)       PROJECT="$2"; shift ;;
    --region)        REGION="$2"; shift ;;
    --schedule)      SCHEDULE="$2"; shift ;;
    --time-zone)     TIME_ZONE="$2"; shift ;;
    --job-name)      JOB_NAME="$2"; shift ;;
    --trigger-id)    TRIGGER_ID="$2"; shift ;;
    --repo-uri)      REPO_URI="$2"; shift ;;
    --branch)        BRANCH="$2"; shift ;;
    --sa-name)       SA_NAME="$2"; shift ;;
    --github-secret) GITHUB_SECRET="$2"; shift ;;
    --push-mode)     PUSH_MODE="$2"; shift ;;
    --dry-run)       DRY_RUN=true ;;
    -h|--help)       sed -n '2,20p' "$0"; exit 0 ;;
    *) echo "Unknown arg: $1" >&2; exit 1 ;;
  esac
  shift
done

if [[ -z "$PROJECT" ]]; then
  echo "Error: --project PROJECT_ID (or \$GOOGLE_CLOUD_PROJECT) is required." >&2
  exit 1
fi

if [[ -z "$PUSH_MODE" ]]; then
  if [[ -n "$GITHUB_SECRET" ]]; then PUSH_MODE="pr"; else PUSH_MODE="none"; fi
fi

case "$PUSH_MODE" in
  none|pr|main) ;;
  *) echo "Error: --push-mode must be one of: none, pr, main (got '$PUSH_MODE')" >&2; exit 1 ;;
esac

if [[ "$PUSH_MODE" != "none" && -z "$GITHUB_SECRET" ]]; then
  echo "Error: --push-mode ${PUSH_MODE} requires --github-secret SECRET_NAME (Secret Manager GitHub PAT)." >&2
  exit 1
fi

SA_EMAIL="${SA_NAME}@${PROJECT}.iam.gserviceaccount.com"

run_cmd() {
  if $DRY_RUN; then
    printf '[dry-run] '
    printf '%q ' "$@"
    printf '\n'
  else
    "$@"
  fi
}

echo "==> 1. Enabling required Google Cloud APIs (Cloud Scheduler, Cloud Build, Vertex AI)..."
APIS=(cloudscheduler.googleapis.com cloudbuild.googleapis.com aiplatform.googleapis.com)
if [[ -n "$GITHUB_SECRET" ]]; then
  APIS+=(secretmanager.googleapis.com)
fi
run_cmd gcloud services enable "${APIS[@]}" --project "$PROJECT"

echo "==> 2. Ensuring service account ${SA_EMAIL} exists with least-privilege roles..."
if $DRY_RUN || ! gcloud iam service-accounts describe "$SA_EMAIL" --project "$PROJECT" >/dev/null 2>&1; then
  run_cmd gcloud iam service-accounts create "$SA_NAME" \
    --display-name "Apigee Skills Release Notes Sync" \
    --project "$PROJECT"
fi

for role in roles/cloudbuild.builds.editor roles/aiplatform.user roles/logging.logWriter; do
  run_cmd gcloud projects add-iam-policy-binding "$PROJECT" \
    --member "serviceAccount:${SA_EMAIL}" \
    --role "$role" \
    --condition=None \
    --quiet
done

run_cmd gcloud iam service-accounts add-iam-policy-binding "$SA_EMAIL" \
  --project "$PROJECT" \
  --member "serviceAccount:${SA_EMAIL}" \
  --role "roles/iam.serviceAccountUser" \
  --quiet

if [[ -n "$GITHUB_SECRET" ]]; then
  echo "==> 2b. Granting Secret Manager accessor on '${GITHUB_SECRET}' to ${SA_EMAIL}..."
  run_cmd gcloud secrets add-iam-policy-binding "$GITHUB_SECRET" \
    --project "$PROJECT" \
    --member "serviceAccount:${SA_EMAIL}" \
    --role "roles/secretmanager.secretAccessor" \
    --quiet
fi

build_payload() {
  python3 - "$@" <<'PY'
import json, re, sys

project, region, sa_email, repo_uri, branch, github_secret, push_mode = sys.argv[1:]
m = re.search(r"github\.com[:/]([^/]+/[^/.]+?)(?:\.git)?$", repo_uri)
owner_repo = m.group(1) if m else ""

lines = [
    "apt-get update && apt-get install -y --no-install-recommends git make zip",
    f"git clone --depth=1 -b {branch} {repo_uri} /workspace/apigee-skills",
    "cd /workspace/apigee-skills",
    f"python3 scripts/sync_release_notes.py --apply --project {project} --location {region}",
    "python3 tests/test_skills.py",
    "make lint",
]

if push_mode in ("pr", "main"):
    lines += [
        'if [ -z "$(git status --porcelain)" ]; then echo "No new skill updates to push."; exit 0; fi',
        'git config user.name "apigee-skills-release-sync[bot]"',
        f'git config user.email "apigee-skills-release-sync@{project}.iam.gserviceaccount.com"',
        "git add skills/ rules/ scripts/release_notes_state.json",
        'if git diff --cached --quiet; then echo "No staged skill changes to push."; exit 0; fi',
        'export TODAY="$(date -u +%Y-%m-%d)"',
        'git commit -m "chore(skills): sync Apigee X release notes (${TODAY})"',
        'AUTH_B64="$(printf \'x-access-token:%s\' "$GITHUB_TOKEN" | base64 | tr -d \'\\n\')"',
    ]
    if push_mode == "main":
        lines.append(
            f'git -c http.extraHeader="Authorization: Basic ${{AUTH_B64}}" push origin HEAD:{branch}'
        )
    else:
        pr_script = "\n".join([
            "python3 - <<'PR_EOF'",
            "import json, os, urllib.error, urllib.request",
            f'url = "https://api.github.com/repos/{owner_repo}/pulls"',
            "data = json.dumps({",
            '    "title": f"chore(skills): sync Apigee X release notes ({os.environ[\'TODAY\']})",',
            '    "head": os.environ["PR_BRANCH"],',
            f'    "base": "{branch}",',
            '    "body": "Automated Apigee X release-notes sync verified by `tests/test_skills.py` and `make lint`.",',
            "}).encode('utf-8')",
            "req = urllib.request.Request(",
            "    url, data=data, method='POST',",
            "    headers={",
            '        "Authorization": "Bearer " + os.environ["GITHUB_TOKEN"],',
            '        "Accept": "application/vnd.github+json",',
            '        "Content-Type": "application/json",',
            "    },",
            ")",
            "try:",
            "    with urllib.request.urlopen(req, timeout=30) as resp:",
            '        print("Opened PR:", json.loads(resp.read()).get("html_url", ""))',
            "except urllib.error.HTTPError as e:",
            '    print("PR API status:", e.code, e.read().decode("utf-8", "replace"))',
            "PR_EOF",
        ])
        lines += [
            'export PR_BRANCH="chore/release-notes-sync-$(date -u +%Y%m%d)"',
            'git checkout -B "$PR_BRANCH"',
            'git -c http.extraHeader="Authorization: Basic ${AUTH_B64}" push -f origin "HEAD:${PR_BRANCH}"',
            pr_script,
        ]

step = {
    "name": "python:3.11-slim",
    "entrypoint": "bash",
    "args": ["-ceu", "\n".join(lines)],
}
payload = {
    "serviceAccount": f"projects/{project}/serviceAccounts/{sa_email}",
    "steps": [step],
    "options": {"logging": "CLOUD_LOGGING_ONLY"},
}
if github_secret and push_mode in ("pr", "main"):
    step["secretEnv"] = ["GITHUB_TOKEN"]
    payload["availableSecrets"] = {
        "secretManager": [
            {
                "versionName": f"projects/{project}/secrets/{github_secret}/versions/latest",
                "env": "GITHUB_TOKEN",
            }
        ]
    }

print(json.dumps(payload, indent=2))
PY
}

if [[ -n "$TRIGGER_ID" ]]; then
  TARGET_URI="https://cloudbuild.googleapis.com/v1/projects/${PROJECT}/locations/${REGION}/triggers/${TRIGGER_ID}:run"
  BODY="{\"branchName\":\"${BRANCH}\"}"
else
  TARGET_URI="https://cloudbuild.googleapis.com/v1/projects/${PROJECT}/locations/${REGION}/builds"
  BODY="$(build_payload "$PROJECT" "$REGION" "$SA_EMAIL" "$REPO_URI" "$BRANCH" "$GITHUB_SECRET" "$PUSH_MODE")"
fi

echo "==> 3. Creating or updating Cloud Scheduler job '${JOB_NAME}' (${SCHEDULE} ${TIME_ZONE}, push-mode=${PUSH_MODE})..."
if ! $DRY_RUN && gcloud scheduler jobs describe "$JOB_NAME" --location "$REGION" --project "$PROJECT" >/dev/null 2>&1; then
  ACTION="update"
  HEADER_FLAG="--update-headers"
else
  ACTION="create"
  HEADER_FLAG="--headers"
fi

run_cmd gcloud scheduler jobs "$ACTION" http "$JOB_NAME" \
  --project "$PROJECT" \
  --location "$REGION" \
  --schedule "$SCHEDULE" \
  --time-zone "$TIME_ZONE" \
  --uri "$TARGET_URI" \
  --http-method POST \
  "$HEADER_FLAG" "Content-Type=application/json" \
  --message-body "$BODY" \
  --oauth-service-account-email "$SA_EMAIL" \
  --oauth-token-scope "https://www.googleapis.com/auth/cloud-platform" \
  --description "Daily check of Google Cloud Apigee release notes to sync updates into apigee-skills"

echo "Done. Trigger an immediate test run anytime with:"
echo "  gcloud scheduler jobs run ${JOB_NAME} --location ${REGION} --project ${PROJECT}"
