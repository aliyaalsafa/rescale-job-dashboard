#!/usr/bin/env bash
# Compatible with macOS Bash 3.2. Jobs run in separate process groups so a
# timeout can stop both the Docker client and its Compose plugin.
set -u -o pipefail
set -m

# With job control enabled, background commands inherit the caller's stdin.
# Compose can still read it with -T, which only disables the container TTY.
# Give every phase EOF so macOS cannot stop a worker for reading the terminal.
exec </dev/null

minutes=${TEST_TIMEOUT_MINUTES-30}
# The build gets the remaining time. Changing the overall limit never makes
# a stuck service, test or cleanup wait longer. Revisit after a full cold run.
startup=120
checks=120
cleanup=60
if [[ ! $minutes =~ ^[1-9][0-9]{0,5}$ ]] || (( minutes * 60 <= startup + checks + cleanup )); then
    echo "TEST_TIMEOUT_MINUTES must be a whole number from 6 to 999999." >&2
    exit 2
fi
build=$((minutes * 60 - startup - checks - cleanup))

project="rescale-test-$$-$RANDOM"
echo "Test project: $project"
# Ignore local Compose overrides and credentials, even in a running dev checkout.
unset COMPOSE_FILE COMPOSE_PROJECT_NAME COMPOSE_PROFILES COMPOSE_ENV_FILES
compose=(docker compose -p "$project" --env-file /dev/null -f docker-compose.test.yml)
down=("${compose[@]}" down --volumes --remove-orphans --rmi local)

build_images() {
    docker compose version &&
        docker info --format 'Docker Engine {{.ServerVersion}}' &&
        "${compose[@]}" pull db &&
        "${compose[@]}" build backend mcp tests frontend
}

start_services() {
    # Compose waits for the authenticated database health check before migrate.
    echo "Applying test database migrations"
    "${compose[@]}" run --rm -T backend python manage.py migrate --noinput || return $?
    echo "Starting the Django server"
    "${compose[@]}" up -d backend || return $?
    echo "Waiting for Django's database-backed health check"
    "${compose[@]}" exec -T backend python -m config.wait_for_backend || return $?
    echo "Starting MCP and checking initialization and tool discovery"
    "${compose[@]}" up -d --no-deps mcp || return $?
    "${compose[@]}" run --rm -T --no-deps tests python -m src.wait_for_mcp
}

run_tests() {
    "${compose[@]}" run --rm -T --no-deps frontend &&
        "${compose[@]}" exec -T backend python manage.py check &&
        "${compose[@]}" exec -T backend python manage.py migrate --check &&
        "${compose[@]}" exec -T backend python manage.py makemigrations --check --dry-run &&
        "${compose[@]}" exec -T backend python manage.py test --noinput --verbosity 2 &&
        "${compose[@]}" run --rm -T --no-deps tests
}

timeout_report() {
    # A stopped host process can leave every container healthy. This extra
    # clue is optional so hosts without ps still get the Docker report.
    if command -v ps >/dev/null && [[ $(ps -p "$worker" -o stat= 2>/dev/null) == *T* ]]; then
        echo "The host worker is stopped. Check terminal input and shell job control."
    fi
    # Use the same isolated project, including any containers that have exited.
    echo "== Container states for $project =="
    "${compose[@]}" ps --all || echo "Could not read container states."
    echo "== Recent logs for $project (up to 40 lines per container) =="
    "${compose[@]}" logs --no-color --timestamps --tail 40 || echo "Could not read container logs."
}

# Stop the worker and collect diagnostics concurrently in the last five
# seconds. Even an unresponsive Docker daemon must leave cleanup its full time.
worker=
report=
run_phase() {
    local phase=$1 limit=$2 start=$SECONDS result
    shift 2
    echo "== $phase (limit ${limit}s) =="
    (set +m; "$@") &
    worker=$!
    while kill -0 "$worker" 2>/dev/null; do
        if (( SECONDS - start >= limit - 5 )); then
            # A stalled test may have printed its name without a newline.
            echo >&2
            echo "$phase timed out: $project, elapsed $((SECONDS-start))s, limit ${limit}s, TEST_TIMEOUT_MINUTES=$minutes" >&2
            if [[ $phase == build ]]; then
                echo "For slow downloads, increase TEST_TIMEOUT_MINUTES, e.g. make test TEST_TIMEOUT_MINUTES=60" >&2
            fi
            kill -TERM -- "-$worker" 2>/dev/null
            (set +m; timeout_report) >&2 &
            report=$!
            while (( SECONDS - start < limit )); do
                kill -0 -- "-$worker" 2>/dev/null || kill -0 -- "-$report" 2>/dev/null || break
                sleep 1
            done
            kill -KILL -- "-$worker" 2>/dev/null
            if kill -KILL -- "-$report" 2>/dev/null; then
                echo "Docker diagnostics did not finish before the $phase deadline." >&2
            fi
            worker=
            report=
            return 124
        fi
        sleep 1
    done
    wait "$worker"
    result=$?
    worker=
    if (( result == 0 )); then
        echo "$phase finished in $((SECONDS-start))s"
    else
        echo "$phase failed after $((SECONDS-start))s (exit $result)" >&2
    fi
    return "$result"
}

finish() {
    local original=$? result
    trap - EXIT
    trap '' INT TERM HUP
    # An interrupt can arrive before the current phase has finished.
    if [[ -n $worker ]]; then
        kill -KILL -- "-$worker" 2>/dev/null
    fi
    if [[ -n $report ]]; then
        kill -KILL -- "-$report" 2>/dev/null
    fi
    run_phase cleanup "$cleanup" "${down[@]}"
    result=$?
    if (( result != 0 )); then
        if (( original == 0 && result == 124 )); then
            echo "tests passed, cleanup timed out" >&2
        fi
        echo "Cleanup incomplete. Recovery command: ${down[*]}" >&2
    fi
    if (( original != 0 )); then
        exit "$original"
    fi
    exit "$result"
}

trap finish EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
trap 'exit 129' HUP

run_phase build "$build" build_images || exit $?
run_phase startup "$startup" start_services || exit $?
run_phase tests "$checks" run_tests || exit $?
