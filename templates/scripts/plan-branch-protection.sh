#!/usr/bin/env bash
set -euo pipefail

# OpenForge Branch Protection Planner & Enforcement Tool
# Queries active check-runs on the target branch, compares against standard baseline,
# and safely plans or applies branch protection rules.

repo="${1:-$(gh repo view --json nameWithOwner -q .nameWithOwner 2>/dev/null || echo "")}"
branch="${2:-main}"
apply=false

for arg in "$@"; do
  if [[ "$arg" == "--apply" ]]; then
    apply=true
  fi
done

if [[ -z "$repo" ]]; then
  echo "Usage: $0 <owner/repo> [branch] [--apply]" >&2
  exit 1
fi

echo "======================================================================"
echo "OpenForge Branch Protection Planner"
echo "Repository : $repo"
echo "Branch     : $branch"
echo "Mode       : $(if [ "$apply" = true ]; then echo "APPLY (live mutation)"; else echo "PLAN (dry-run)"; fi)"
echo "======================================================================"

if ! command -v gh >/dev/null 2>&1; then
  echo "Error: GitHub CLI (gh) is required." >&2
  exit 1
fi

echo "Fetching recent commits and check-runs from GitHub..."

# Fetch latest commit SHA on target branch
commit_sha=$(gh api "repos/$repo/commits/$branch" --jq '.sha' 2>/dev/null || echo "")
if [[ -z "$commit_sha" ]]; then
  echo "Error: Could not fetch latest commit on branch '$branch' for $repo." >&2
  exit 1
fi

echo "Latest Commit: $commit_sha"

# Fetch check runs for the latest commit
detected_checks=$(gh api "repos/$repo/commits/$commit_sha/check-runs" --jq '.check_runs[].name' 2>/dev/null | sort -u || true)

# Standard requested checks for OpenForge Tier 1 repositories
standard_requested=(
  "repository-check"
  "adr-validation"
  "supply-chain"
  "compliance-tests"
  "markdown"
)

# Gates only some repositories define: enforced when observed, never reported as missing.
# A separate list keeps the plan output sensible for downstream repositories without them.
conditional_requested=(
  "rust-quality"
  "portfolio-validation"
  "agent-contract"
)

echo ""
echo "Detected CI Check Contexts on '$branch':"
if [[ -z "$detected_checks" ]]; then
  echo "  (No check-runs detected yet on latest commit)"
else
  while IFS= read -r check; do
    echo "  ✓ $check"
  done <<< "$detected_checks"
fi

echo ""
echo "Standard Requested Checks Evaluation:"
ready_contexts=()
missing_contexts=()

for req in "${standard_requested[@]}"; do
  if echo "$detected_checks" | grep -qx "$req"; then
    echo "  ✓ $req (Active)"
    ready_contexts+=("$req")
  else
    echo "  ? $req (Missing or not yet run on latest commit)"
    missing_contexts+=("$req")
  fi
done

for req in "${conditional_requested[@]}"; do
  if echo "$detected_checks" | grep -qx "$req"; then
    echo "  ✓ $req (Active)"
    ready_contexts+=("$req")
  else
    echo "  - $req (not observed; not required)"
  fi
done

echo ""
echo "======================================================================"
if [[ ${#ready_contexts[@]} -ge 1 ]]; then
  plan_status="READY"
  echo "Plan Status: READY"
  echo "Contexts to be enforced (${#ready_contexts[@]}): ${ready_contexts[*]}"
else
  plan_status="BLOCKED"
  echo "Plan Status: BLOCKED (No matching standard checks observed on latest commit)"
fi
echo "======================================================================"

if [[ "$apply" == true ]]; then
  if [[ "$plan_status" != "READY" ]]; then
    echo "Cannot apply branch protection while plan status is BLOCKED." >&2
    exit 1
  fi

  # The PUT replaces the required-check list, so read what is already required and keep it.
  # Only "Branch not protected" means there is nothing to keep; a plain 404 can be a
  # permission problem.
  read_error=$(mktemp)
  if ! existing=$(gh api "repos/$repo/branches/$branch/protection" 2>"$read_error"); then
    if grep -q "Branch not protected (HTTP 404)" "$read_error"; then
      existing='{}'
    else
      cat "$read_error" >&2
      rm -f "$read_error"
      echo "Error: could not read existing branch protection; nothing was changed." >&2
      exit 1
    fi
  fi
  rm -f "$read_error"

  echo "Applying branch protection to $repo @ $branch..."

  # Build JSON payload. `checks` (not `contexts`) keeps each existing check's app binding;
  # a null app_id means any app, which the API spells -1.
  contexts_json=$(printf '%s\n' "${ready_contexts[@]}" | jq -R . | jq -s .)
  payload=$(jq -n --argjson ctx "$contexts_json" --argjson existing "$existing" '
    ($existing.required_status_checks // {}) as $current
    | [($current.checks // [])[] | {context, app_id: (.app_id // -1)}] as $checks
    | ($checks + [(($current.contexts // []) - [$checks[].context])[] | {context: .}]) as $kept
    | {
        required_status_checks: {
          strict: true,
          checks: ($kept + [($ctx - [$kept[].context])[] | {context: .}])
        },
        enforce_admins: false,
        required_pull_request_reviews: null,
        restrictions: null
      }')
  echo "Required checks after apply: $(jq -r '[.required_status_checks.checks[].context] | join(" ")' <<< "$payload")"

  gh api -X PUT "repos/$repo/branches/$branch/protection" --input - <<< "$payload"
  echo "✅ Branch protection applied successfully."
else
  echo ""
  echo "--apply also keeps any check already required on the branch."
  echo "Dry-run plan complete. To apply these settings to GitHub, run:"
  echo "  $0 $repo $branch --apply"
fi
