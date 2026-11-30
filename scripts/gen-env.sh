#!/usr/bin/env bash
# Creates an env file from .env.example and fills every empty secret with a random value.
# Leaves ANTHROPIC_API_KEY empty: add your own key by hand if you need it.
#
# Usage: gen-env.sh [OUTPUT [EXTRA_TEMPLATE...]]
#   OUTPUT defaults to .env. Extra templates are appended to .env.example (the E2E stack adds
#   deploy/e2e.env.example). It never prints a value and never overwrites a file.
set -euo pipefail
cd "$(dirname "$0")/.."

output="${1:-.env}"
if [[ $# -gt 0 ]]; then shift; fi

if [[ -f "$output" ]]; then
  echo "$output already exists. Delete it first if you want new secrets." >&2
  exit 1
fi

umask 077
cat .env.example "$@" | while IFS= read -r line || [[ -n "$line" ]]; do
  if [[ "$line" =~ ^([A-Z0-9_]+)=$ && "${BASH_REMATCH[1]}" != "ANTHROPIC_API_KEY" ]]; then
    # 32 random bytes: 64 hex characters, above the control token's 32-character minimum.
    echo "${BASH_REMATCH[1]}=$(openssl rand -hex 32)"
  else
    echo "$line"
  fi
done > "$output"

echo "Created $output with generated secrets (permissions 600)."
