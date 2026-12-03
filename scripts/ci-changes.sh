#!/usr/bin/env bash
# Decide which CI jobs a change needs. Reads changed file paths on stdin (one per line) and
# prints `name=true|false` lines for $GITHUB_OUTPUT.
#
# Safe by default: a path that matches no rule below turns everything on. Only paths known to
# be documentation turn nothing on. CI and build plumbing (.github, Makefile, this script)
# turns everything on, because those change how every job runs.
#
# Usage: git diff --name-only BASE HEAD | scripts/ci-changes.sh
set -euo pipefail

python=false web=false contracts=false integration=false compose=false e2e=false

all() { python=true web=true contracts=true integration=true compose=true e2e=true; }

while IFS= read -r f; do
  [ -z "$f" ] && continue
  case "$f" in
    .github/* | Makefile | scripts/ci-changes.sh) all ;;
    tools/fake_llm/* | services/* | pyproject.toml | uv.lock | tests/*)
      python=true integration=true contracts=true compose=true e2e=true ;;
    contracts/*)
      python=true integration=true contracts=true web=true compose=true e2e=true ;;
    web/*)
      web=true contracts=true e2e=true ;;
    deploy/redis/*)
      python=true integration=true compose=true e2e=true ;;
    deploy/*) # tests/infra_tests reads the E2E overlay and the web image's files
      python=true compose=true e2e=true ;;
    scripts/gen-env.sh) # generates the E2E stack's secrets
      compose=true e2e=true ;;
    scripts/*.py) # pytest collects scripts/ in the python job
      python=true compose=true ;;
    scripts/*)
      compose=true ;;
    .dockerignore) # decides what goes into the images
      compose=true e2e=true ;;
    .claude/skills/e2e-tests/*) # tests/infra_tests checks the skill's examples against the code
      python=true ;;
    docs/* | .claude/* | *.md | LICENSE | .gitignore | .gitleaks.toml | .pre-commit-config.yaml | .editorconfig)
      ;; # documentation and repo hygiene: the secret scan (always on) is enough
    *) all ;;
  esac
done

for name in python web contracts integration compose e2e; do
  echo "$name=${!name}"
done
