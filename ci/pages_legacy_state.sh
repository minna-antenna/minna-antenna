#!/usr/bin/env bash
# GET-only evidence collection. Also used by the owner before enabling the new workflow.
set -euo pipefail
evidence="$1"
repo='repos/minna-antenna/minna-antenna'
gh api --method GET "$repo/pages" > "$evidence/pages.json"
gh api --method GET "$repo/actions/workflows?per_page=100" > "$evidence/workflows.json"
for state in requested waiting pending queued in_progress; do
    gh api --method GET "$repo/actions/runs?status=$state&per_page=100" > "$evidence/runs-$state.json"
done
python "$(dirname "$0")/release_guard.py" --legacy-only --preflight "$evidence"
