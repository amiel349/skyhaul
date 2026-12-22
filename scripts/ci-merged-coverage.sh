#!/usr/bin/env bash
# Combine the coverage of the unit tests and of every integration part, and check it against the
# [merged] floors of scripts/coverage_floors.toml. The table also goes to the job summary.
#
# Usage: scripts/ci-merged-coverage.sh DIR   (DIR/coverage-<part>/.coverage for each part)
set -euo pipefail

data="$1"
parts=(unit api drone_sim "the rest")

files=() missing=false
for part in "${parts[@]}"; do
  file="$data/coverage-$part/.coverage"
  files+=("$file")
  if [ ! -f "$file" ]; then
    echo "::error::No coverage data of: $part"
    missing=true
  fi
done
if "$missing"; then
  echo "The jobs passed but their data is not here: the download failed, or the data is older than
7 days. Re-run this job, or all jobs if it is that old."
  exit 1
fi

# -W error: coverage only warns about a file it cannot read, and would go on without it.
uv run python -W error -m coverage combine --keep "${files[@]}"
uv run coverage json
code=0
table="$(uv run python scripts/check_coverage.py --table merged)" || code=$?
echo "$table"
if [ -n "${GITHUB_STEP_SUMMARY:-}" ]; then
  printf '### Coverage, unit and integration tests together\n\n```\n%s\n```\n' "$table" >> "$GITHUB_STEP_SUMMARY"
fi
exit "$code"
