#!/usr/bin/env bash
set -euo pipefail

mode="$1"
evidence=$(mktemp -d "$RUNNER_TEMP/topic-kichi-preflight.XXXXXXXX")
repo="repos/$GITHUB_REPOSITORY"
# These directories must be mounted by the protected release infrastructure.
# The mutable checkout is not an input or trust store.
checkout=$(pwd -P)
input=$(realpath -e "${TOPIC_KICHI_RELEASE_INPUT_DIR:?protected input directory required}")
verifier=$(realpath -e "${TOPIC_KICHI_TRUSTED_VERIFIER_DIR:?protected verifier directory required}")
[[ -d "$input" && -d "$verifier" ]]
for directory in "$input" "$verifier"; do
  [[ "$directory" != "$checkout" && "$directory" != "$checkout/"* ]]
done
registry="$input/registry.json"
inventory="$input/inventory.json"
record="$input/recovery-record.json"
proof="$input/restore-proof.json"
risk="$input/recovery-risk-approval.json"

# Fail before the first API call when local authorization or recovery evidence is missing.
[[ "$GITHUB_WORKFLOW_REF" == "$GITHUB_REPOSITORY/.github/workflows/pages-manual.yml@refs/heads/main" ]]
[[ "$APPROVED_COMMIT" =~ ^[0-9a-f]{40}$ && "$APPROVED_COMMIT" == "$GITHUB_SHA" ]]
[[ "$AUTHORIZED_COMMIT" == "$APPROVED_COMMIT" ]]
[[ "$PUBLISH_CONFIRMATION" == "PUBLISH topic-kichi.com $APPROVED_COMMIT" ]]
[[ "$APPROVED_REGISTRY_SHA256" =~ ^[0-9a-f]{64}$ ]]
[[ "$REVIEWED_RECOVERY_SHA256" =~ ^[0-9a-f]{64}$ ]]
[[ "$REVIEWED_RECOVERY_SHA256" == "$VERIFIED_RECOVERY_SHA256" ]]
printf '%s  %s\n' "$APPROVED_REGISTRY_SHA256" "$registry" | sha256sum --check --status
if ! jq -e '.draft == false and .publication_allowed == true and .rights_clearance_complete == true' \
  "$registry" >/dev/null; then
  echo 'Deployment blocked: formal release flags are closed' >&2
  exit 1
fi
[[ "${TOPIC_KICHI_VERIFIER_SHA256:-}" =~ ^[0-9a-f]{64}$ ]]
[[ "${TOPIC_KICHI_TRUST_POLICY_SHA256:-}" =~ ^[0-9a-f]{64}$ ]]
[[ "$(realpath -e "$verifier/deployment_gate.py")" == "$verifier/deployment_gate.py" ]]
[[ "$(realpath -e "$verifier/trust/policy.json")" == "$verifier/trust/policy.json" ]]
printf '%s  %s\n' "$TOPIC_KICHI_VERIFIER_SHA256" "$verifier/deployment_gate.py" | sha256sum --check --status
printf '%s  %s\n' "$TOPIC_KICHI_TRUST_POLICY_SHA256" "$verifier/trust/policy.json" | sha256sum --check --status
printf '%s  %s\n' "$REVIEWED_RECOVERY_SHA256" "$record" | sha256sum --check --status
proof_sha=$(jq -er '.restore_proof_sha256' "$record")
[[ "$proof_sha" =~ ^[0-9a-f]{64}$ ]]
printf '%s  %s\n' "$proof_sha" "$proof" | sha256sum --check --status
if [[ "$(jq -r '.method' "$record")" == validated_reconstruction ]]; then
  risk_sha=$(jq -er '.risk_approval_sha256' "$record")
  [[ "$risk_sha" =~ ^[0-9a-f]{64}$ ]]
  printf '%s  %s\n' "$risk_sha" "$risk" | sha256sum --check --status
  [[ "$APPROVED_RECOVERY_RISK_BINDING_SHA256" =~ ^[0-9a-f]{64}$ ]]
fi
recovery_id=$(jq -er '.production_deployment_id' "$record")
[[ "$recovery_id" =~ ^[1-9][0-9]*$ ]]

case "$mode" in
  package)
    output=(--stage "$RUNNER_TEMP/topic-kichi-staged")
    ;;
  deploy)
    [[ "$ARTIFACT_ID" =~ ^[1-9][0-9]*$ && "$GITHUB_RUN_ID" =~ ^[1-9][0-9]*$ ]]
    gh api "$repo/actions/runs/$GITHUB_RUN_ID/artifacts?name=$ARTIFACT_NAME" > "$evidence/artifacts.json"
    gh api "$repo/actions/artifacts/$ARTIFACT_ID/zip" > "$evidence/pages.zip"
    output=(--artifact "$evidence/pages.zip")
    ;;
  *)
    exit 2
    ;;
esac

bash "$(dirname "$0")/pages_legacy_state.sh" "$evidence"
gh api "$repo/environments/github-pages" > "$evidence/environment.json"
gh api "$repo/environments/github-pages/deployment-branch-policies" > "$evidence/branches.json"
gh api "$repo/deployments/$recovery_id" > "$evidence/recovery-deployment.json"
gh api "$repo/deployments/$recovery_id/statuses?per_page=1" > "$evidence/recovery-statuses.json"
gh api "$repo/rulesets/29392466" > "$evidence/main-ruleset.json"
gh api "$repo/rules/branches/main" > "$evidence/main-rules.json"
gh api "$repo/branches/main" > "$evidence/main.json"
python ci/release_guard.py --preflight "$evidence" --checkout-sha "$(git rev-parse HEAD)" \
  --registry "$registry" --inventory "$inventory" \
  --recovery-record "$record" --restore-proof "$proof" --risk-approval "$risk" \
  --backup-readback "$input/backup-readback.json" --source "$input/site" "${output[@]}"

if [[ "$mode" == package ]]; then
  artifact_dir="$RUNNER_TEMP/topic-kichi-artifact"
  mkdir "$artifact_dir"
  python ci/pack_pages_artifact.py --site "$RUNNER_TEMP/topic-kichi-staged" \
    --inventory "$inventory" --output "$artifact_dir/artifact.tar"
  signed_artifact=(--pages-tar "$artifact_dir/artifact.tar")
else
  signed_artifact=(--pages-zip "$evidence/pages.zip")
fi
python "$verifier/deployment_gate.py" --bundle "$input" \
  "${signed_artifact[@]}" --deployment-sha "$APPROVED_COMMIT"

# Recheck main immediately before upload or deployment, and legacy activity again at deployment.
if [[ "$mode" == deploy ]]; then
  bash "$(dirname "$0")/pages_legacy_state.sh" "$evidence"
fi
[[ "$(gh api "$repo/branches/main" --jq '.commit.sha')" == "$APPROVED_COMMIT" ]]
