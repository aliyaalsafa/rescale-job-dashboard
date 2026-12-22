#!/usr/bin/env bash
# Optional developer checks. Run from the repo root with make up already running.
set -euo pipefail
export PATH="$PATH:/Applications/Docker.app/Contents/Resources/bin"
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT

# Match the printed project exactly. A Docker error must fail this check too.
check_run() {
    local code=0 project filter resources
    make -C "$1" test >"$work/run.log" 2>&1 || code=$?
    cat "$work/run.log"
    project=$(awk '/^Test project: / {print $3}' "$work/run.log")
    [[ $project == rescale-test-* ]]
    filter="label=com.docker.compose.project=$project"
    resources=$(docker ps -aq --filter "$filter")
    [[ -z $resources ]]
    resources=$(docker network ls -q --filter "$filter")
    [[ -z $resources ]]
    resources=$(docker volume ls -q --filter "$filter")
    [[ -z $resources ]]
    if [[ ${2-} == failure ]]; then
        [[ $code -ne 0 ]]
        grep -q 'AssertionError: intentional cleanup check' "$work/run.log"
        grep -q '^cleanup finished in ' "$work/run.log"
    else
        [[ $code -eq 0 ]]
    fi
}

# 1. A fresh local clone has only committed files, with no developer .env.
git clone --quiet --no-local . "$work/clean"
[[ ! -e "$work/clean/.env" ]]
check_run "$work/clean"

# 2. Compare dev containers, Django health, MCP discovery and the Vite proxy.
dev_state() {
    docker compose ps --status running -q | sort
    docker compose exec -T backend python -m config.wait_for_backend
    docker compose exec -T mcp python -m src.wait_for_mcp
    docker compose exec -T frontend node wait-for-frontend.mjs
}
dev_state >"$work/before"
check_run .
dev_state >"$work/after"
diff "$work/before" "$work/after"

# 3. Inject an actual failed assertion only in the copy. Setup errors cannot pass.
cat >"$work/clean/backend/config/test_cleanup.py" <<'PYTHON'
from django.test import TestCase

class CleanupProbe(TestCase):
    def test_failure(self):
        self.fail("intentional cleanup check")
PYTHON
check_run "$work/clean" failure

# 4. Use another untouched clone to exercise quoting in paths with spaces.
git clone --quiet --no-local . "$work/Rescale Review"
check_run "$work/Rescale Review"
echo "All four test runner checks passed."
