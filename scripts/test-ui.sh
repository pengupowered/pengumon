#!/usr/bin/env bash
# Builds the UI test image (Dockerfile.ui: pengumon's Python setup on top of the UI test runner image built by
# tests/ui/runner/build.sh, which has Chromium, Node, puppeteer-core, ESLint, all pinned) and runs the browser tests in a locked-down throwaway
# container. Nothing is installed on the host. Extra args go to pytest.
#   scripts/test-ui.sh                   every UI test
#   scripts/test-ui.sh --quick           the small ones only, in about 20 s: logic, cards, lint, step-file guards (no browser steps)
#   scripts/test-ui.sh -k lint -x        pytest arguments
#   scripts/test-ui.sh --command <cmd...>  run this command in the container instead of pytest
# PENGUMON_JUNIT_DIR=<dir> (CI): pytest also writes <dir>/ui.xml (see scripts/test.sh); the one writable mount.
# The runs (the `full` variant in four slices, the other variants, Firefox) go side by side with pytest-xdist; PENGUMON_UI_WORKERS,
# PENGUMON_TEST_CPUS, PENGUMON_TEST_MEMORY and PENGUMON_TEST_TIMEOUT change how many, and the container's limits:
# tests/ui/kit/limits.sh.
# Fake clock (scripts/test-clock.sh --ui, docs/testing.md "Tests at other clock times"):
# PENGUMON_FAKE_EPOCH (the start, as epoch seconds; PENGUMON_FAKE_TIME is not used here) and PENGUMON_TEST_TZ. libfaketime is
# preloaded for the test process and the apps; Node and the page shift Date by the same offset (tests/ui/clock.mjs), so they
# all read one clock.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
# A run whose containers dump core fails (scripts/lib-crash-check.sh).
. "$ROOT/scripts/lib-crash-check.sh"
crash_check_begin
BASE="${UI_RUNNER_BASE:-localhost/ui-test-runner:1}"
RUNNER="${UI_RUNNER_DIR:-}"  # optional: a directory with a run.sh taking <image> <command...>

. "$ROOT/tests/ui/kit/limits.sh"
tests=(tests/test_ui_smoke.py tests/test_ui_cards.py tests/test_ui_logic.py tests/test_ui_lint.py tests/test_ui_steps.py tests/test_ui_kit.py)
most=
if [ "${1:-}" = "--quick" ]; then  # while working on a card; a merge needs the whole suite
    shift
    tests=("${tests[@]:1}")
    most=2
fi
ui_limits PENGUMON $most  # sets workers, pytest_args and container_args
# One browser run may take 420 s (test_ui_smoke.py RUN_TIMEOUT_S), so the hang guard (pyproject.toml) allows 480 here.
cmd=(python -m pytest -q -p no:cacheprovider -o faulthandler_timeout=480 "${pytest_args[@]}" "${tests[@]}")
mounts=()
env=()
if [ -n "${PENGUMON_TEST_TZ:-}" ]; then env+=(-e "TZ=$PENGUMON_TEST_TZ"); fi
if [ -n "${PENGUMON_STEP_ONLY:-}" ]; then env+=(-e "PENGUMON_STEP_ONLY=$PENGUMON_STEP_ONLY"); fi  # (debugging: only the steps whose label holds this text)
if [ "${1:-}" = "--command" ]; then
    shift
    cmd=("$@")
    set --
elif [ -n "${PENGUMON_JUNIT_DIR:-}" ]; then
    mounts=(-v "$PENGUMON_JUNIT_DIR:/junit:rw")
    cmd+=(--junitxml=/junit/ui.xml -o junit_family=xunit1)
fi

if ! podman image exists "$BASE"; then
    echo "base image $BASE is missing: run tests/ui/runner/build.sh first" >&2
    exit 1
fi

# The only step with network access (pip, for the hash-locked Python test requirements).
# Run by id, not by a tag, so two runs at once never test each other's code. The image is tagged per work tree and the
# work tree's previous image is removed after the build (scripts/lib-test-image.sh): no dangling images are left.
. "$ROOT/scripts/lib-test-image.sh"
build_test_image pengumon-ui-test "$ROOT" Dockerfile.ui --build-arg "BASE=$BASE"

# Fake clock: one fixed offset from the real clock, worked out now (after the build), not "start at <time>" as scripts/test.sh
# does: pytest and the apps it starts begin at different moments, and each would begin at that time on its own; Node and
# the page add the same offset. With an offset they all read the same clock. The run starts at PENGUMON_FAKE_EPOCH plus the seconds podman needs.
# Only the Python processes (pytest and the apps it starts) keep libfaketime: Node and Chromium shift Date by the same
# offset in JavaScript (PENGUMON_FAKE_OFFSET_S, tests/ui/clock.mjs), since preloaded it made Chromium about four times slower.
if [ -n "${PENGUMON_FAKE_EPOCH:-}" ]; then
    offset=$((PENGUMON_FAKE_EPOCH - $(date +%s)))
    env+=(-e "LD_PRELOAD=/usr/lib/x86_64-linux-gnu/faketime/libfaketime.so.1" -e FAKETIME_DONT_FAKE_MONOTONIC=1
          -e "FAKETIME=$(printf '%+d' "$offset")s" -e "PENGUMON_FAKE_OFFSET_S=$offset" -e "PENGUMON_FAKE_EPOCH=$PENGUMON_FAKE_EPOCH")
fi

# A shared runner script, when UI_RUNNER_DIR names one (several projects keeping the hardening in one place).
if [ -n "$RUNNER" ] && [ -x "$RUNNER/run.sh" ]; then
    exec "$RUNNER/run.sh" "$built" "${cmd[@]}" "$@"  # (no JUnit mount through a shared runner)
fi

# container_args: the throwaway container has no network, a read-only root, no capabilities and caps on memory, CPU and processes
# (each flag is explained in tests/ui/kit/limits.sh). TEST_CPU_ARGS: a low CPU weight, the live apps on the host come first.
crash_check_run podman run "${container_args[@]}" "${TEST_CPU_ARGS[@]}" "${mounts[@]}" "${env[@]}" "$built" "${cmd[@]}" "$@"
