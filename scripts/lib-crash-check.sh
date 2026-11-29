# shellcheck shell=bash
# A test run must not leave core dumps on the host. Each one shows up as a new system error in PenguPulse, and by
# 2026-11-23 test browsers had left 2 852 of them on the build machine. So a run whose containers dumped core fails, and says
# which program crashed. The same file is in Pengumon, PenguWatch and PenguPulse; keep the copies the same.
#
#   . "$ROOT/scripts/lib-crash-check.sh"
#   crash_check_begin        from here on, every `podman run` / `podman create` by this script or anything it starts
#                            (other scripts, Python) is labelled pengu.testrun=<this run>: a stand-in podman goes first
#                            on PATH. ("$CT" run works too when CT is plain "podman".)
#   ... the tests ...
#   crash_check_end STATUS   lists the core dumps made since crash_check_begin in this run's containers. Returns 1 if
#                            there were any, otherwise STATUS.
#
# Where the facts come from: systemd-coredump's journal entries (the crashed process's cgroup names its container) and
# podman's event log (which containers carried this run's label; containers removed by --rm are still in it). Without
# podman (CONTAINER=docker in CI) it does nothing; without journalctl it says it was skipped.

crash_check_begin() {
    CRASH_RUN="$(date +%s)-$$-$RANDOM"
    CRASH_SINCE="$(date +%s)"
    # A script started by one that already called crash_check_begin finds the outer stand-in first on PATH: use the
    # real podman, so its containers carry only its own label (and it reports its own crashes).
    CRASH_PODMAN="${CRASH_PODMAN:-$(command -v podman || true)}"
    [ -n "$CRASH_PODMAN" ] || return 0
    CRASH_SHIM="$(mktemp -d "${TMPDIR:-/tmp}/crash-check.XXXXXX")"
    cat > "$CRASH_SHIM/podman" <<SHIM
#!/bin/sh
# Stand-in for podman during a test run (scripts/lib-crash-check.sh): labels each new container with the run.
case "\${1:-}" in
    run|create) sub="\$1"; shift; exec "$CRASH_PODMAN" "\$sub" --label "pengu.testrun=$CRASH_RUN" "\$@" ;;
esac
exec "$CRASH_PODMAN" "\$@"
SHIM
    chmod 700 "$CRASH_SHIM/podman"
    PATH="$CRASH_SHIM:$PATH"
    export CRASH_RUN CRASH_SINCE CRASH_PODMAN PATH
}

# crash_check_dumps SINCE ID...: one line per core dump since SINCE (Unix seconds) in the containers with these IDs.
crash_check_dumps() {
    local since="$1" line exe sig; shift
    [ $# -gt 0 ] || return 0
    local pattern; pattern="libpod-($(IFS='|'; echo "$*"))\\.scope"
    journalctl --no-pager -q -o json MESSAGE_ID=fc2e22bc6ee647b6b90729ab34a250b1 --since "@$since" 2>/dev/null \
        | grep -E "$pattern" \
        | while IFS= read -r line; do
            exe="$(sed -nE 's/.*"COREDUMP_EXE":"([^"]*)".*/\1/p' <<<"$line")"
            sig="$(sed -nE 's/.*"COREDUMP_SIGNAL_NAME":"([^"]*)".*/\1/p' <<<"$line")"
            echo "${exe:-unknown program}${sig:+ ($sig)}"
        done || true
}

crash_check_end() {
    local status="${1:-0}" ids dumps n
    [ -n "${CRASH_SHIM:-}" ] || return "$status"
    rm -rf "$CRASH_SHIM"; PATH="${PATH#"$CRASH_SHIM":}"; CRASH_SHIM=""
    if ! command -v journalctl >/dev/null 2>&1; then
        echo "crash check skipped: needs journalctl" >&2; return "$status"
    fi
    # systemd-coredump writes its journal entry a moment after the crashed process is gone.
    sleep 2
    ids="$("$CRASH_PODMAN" events --stream=false --since "$CRASH_SINCE" --filter "label=pengu.testrun=$CRASH_RUN" \
           --filter event=create --format '{{.ID}}' 2>/dev/null | sort -u)"
    [ -n "$ids" ] || return "$status"
    # shellcheck disable=SC2086  # one argument per container ID
    dumps="$(crash_check_dumps "$CRASH_SINCE" $ids)"
    [ -n "$dumps" ] || return "$status"
    n="$(printf '%s\n' "$dumps" | wc -l)"
    {
        echo "FAIL  crash check: $n core dump(s) in this run's containers. A test must not crash a program; find the cause:"
        printf '%s\n' "$dumps" | sort | uniq -c | sed 's/^/        /'
        echo "      Details: coredumpctl list --since @$CRASH_SINCE"
    } >&2
    return 1
}

# crash_check_run COMMAND...: for scripts that used to end with `exec podman run ...`. Runs the command, passes a stop
# signal (TERM, INT, HUP) on to it as exec did, then runs crash_check_end with its exit status.
crash_check_run() {
    local status=0 child
    "$@" &
    child=$!
    trap 'kill -TERM "$child" 2>/dev/null' TERM INT HUP
    wait "$child" || status=$?
    # A trapped signal ends `wait` early: wait for the command itself to finish.
    while kill -0 "$child" 2>/dev/null; do status=0; wait "$child" || status=$?; done
    trap - TERM INT HUP
    crash_check_end "$status"
}
