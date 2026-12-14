#!/usr/bin/env bash
set -euo pipefail
unset GH_DEBUG GIT_TRACE GIT_TRACE_CURL
export GH_PROMPT_DISABLED=1

[[ "${GITHUB_REPOSITORY:-}" == minna-antenna/minna-antenna ]]
[[ "${GITHUB_EVENT_NAME:-}" == workflow_dispatch && "${GITHUB_REF:-}" == refs/heads/main ]]
[[ "${GITHUB_RUN_ATTEMPT:-}" == 1 ]]
[[ "${TOPIC_KICHI_BUNDLE_COMMIT:-}" =~ ^[a-f0-9]{40}$ ]]
[[ "${TOPIC_KICHI_BUNDLE_SHA256:-}" =~ ^[a-f0-9]{64}$ ]]
[[ -n "${GH_TOKEN:-}" ]]

transport=$(mktemp -d "$RUNNER_TEMP/topic-kichi-transport.XXXXXXXX")
trap 'rm -rf -- "$transport"' EXIT
umask 077
gh api --hostname github.com -H 'Accept: application/vnd.github+json' \
  "repos/minna-antenna/topic-kichi-ci-sandbox/contents/internal-release/Topic-Kichi-Closed-Release-Input-20261214.zip?ref=$TOPIC_KICHI_BUNDLE_COMMIT" \
  --jq '.content' | base64 --decode > "$transport/bundle.zip"
python ci/unpack_release_inputs.py "$transport/bundle.zip" "$TOPIC_KICHI_BUNDLE_SHA256" \
  "$RUNNER_TEMP/topic-kichi-release"
