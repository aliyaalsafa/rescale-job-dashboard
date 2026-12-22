#!/usr/bin/env bash
# Compatible with macOS Bash 3.2. Jobs run in separate process groups so a
# timeout can stop both the Docker client and its Compose plugin.
set -u -o pipefail
set -m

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
        "${compose[@]}" build backend
}

start_services() {
    # Compose waits for the authenticated database health check before migrate.
    "${compose[@]}" run --rm -T backend python manage.py migrate --noinput &&
        "${compose[@]}" up -d backend &&
        "${compose[@]}" exec -T backend python -m config.wait_for_backend
}

run_tests() {
    "${compose[@]}" exec -T backend python manage.py check &&
        "${compose[@]}" exec -T backend python manage.py migrate --check &&
        "${compose[@]}" exec -T backend python manage.py makemigrations --check --dry-run &&
        "${compose[@]}" exec -T backend python manage.py test --noinput --verbosity 2
}

# Reserve the last five seconds of each phase for stopping a hung command.
# Never let that grace period take time away from the next phase.
worker=
run_phase() {
    local phase=$1 limit=$2 start=$SECONDS result
    shift 2
    echo "== $phase (limit ${limit}s) =="
    (set +m; "$@") &
    worker=$!
    while kill -0 "$worker" 2>/dev/null; do
        if (( SECONDS - start >= limit - 5 )); then
            echo "$phase timed out: $project, elapsed $((SECONDS-start))s, limit ${limit}s, TEST_TIMEOUT_MINUTES=$minutes" >&2
            if [[ $phase == build ]]; then
                echo "For slow downloads, increase TEST_TIMEOUT_MINUTES, e.g. make test TEST_TIMEOUT_MINUTES=60" >&2
            fi
            kill -TERM -- "-$worker" 2>/dev/null
            while kill -0 -- "-$worker" 2>/dev/null && (( SECONDS - start < limit )); do
                sleep 1
            done
            kill -KILL -- "-$worker" 2>/dev/null
            worker=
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
