#!/usr/bin/env bash
# The result of the required integration check, from the results of the jobs it stands for
# (.github/workflows/ci.yml). Everything but the two known passes fails.
#
# CHANGES  result of the "Changed paths" job
# NEEDED   its answer: does this change need the integration tests (true or false)
# PARTS    result of all integration parts together
set -euo pipefail

echo "changed paths: ${CHANGES:-}, integration needed: ${NEEDED:-}, parts: ${PARTS:-}"
case "${CHANGES:-}/${NEEDED:-}/${PARTS:-}" in
  success/true/success) echo "Every part passed." ;;
  success/false/skipped) echo "This change needs no integration tests." ;;
  *)
    echo "::error::Not a pass: see the results on the line above, and the job that failed."
    exit 1
    ;;
esac
