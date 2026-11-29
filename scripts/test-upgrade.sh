#!/usr/bin/env bash
# Tests an upgrade of the container image the way a user does it (compose.release.yaml): an older release's published
# image runs on a data volume and writes its database; it is stopped; this build's image starts on the same volume.
# Podman by default (CONTAINER=docker works too); the same script runs locally and in CI (job "upgrade" in ci.yml).
#
#   scripts/test-upgrade.sh                     from the previous release and from the oldest supported one
#   scripts/test-upgrade.sh --from oldest       from one starting release: oldest, previous, or a version (0.25.2)
#   scripts/test-upgrade.sh --prebuilt          build this build's image from the wheel in dist/ (as CI does)
#   scripts/test-upgrade.sh --image NAME        use an image that already exists as this build
#
# The oldest supported release is the one line in scripts/oldest-supported-release (docs/releasing.md). The previous
# release is the newest published release that is not this version (the GitHub releases through `gh` when it is signed
# in, else the newest other tag in this checkout).
#
# Per starting release: the old image runs with the compose file's flags (read-only root, only NET_RAW, memory and pid
# limits) on a private network, with a config whose targets are on loopback, until it has stored probe samples and its
# first settings revision. Then this build's image starts on the volume and the script checks that it is healthy and
# reports this version, the schema is this build's newest (pengumon.db.migrations.LATEST_VERSION), the old release's
# samples and settings revisions are still there, and its log has no error. The containers, the network and the volume
# are removed at the end, also after a failure or an interrupt. It never touches a container named pengumon.
set -uo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
# A run whose containers dump core fails (scripts/lib-crash-check.sh).
. "$ROOT/scripts/lib-crash-check.sh"
crash_check_begin
CT="${CONTAINER:-podman}"
REPO="${GITHUB_REPOSITORY:-pengupowered/pengumon}"
REGISTRY="ghcr.io/pengupowered/pengumon"
ID="pgupgrade-$$"
IMAGE=""; BUILD_ARGS=(); STAGES="build wheel"; BUILT=0; FROM=()   # STAGES: the builder stages of this build (scripts/lib-test-image.sh)
. "$ROOT/scripts/lib-test-image.sh"

while [ $# -gt 0 ]; do
    case "$1" in
        --from) FROM+=("${2:?--from needs a value}"); shift ;;
        --image) IMAGE="$2"; shift ;;
        --prebuilt) BUILD_ARGS=(--build-arg WHEEL_STAGE=wheel-prebuilt); STAGES="wheel" ;;
        -h|--help) sed -n '2,20p' "${BASH_SOURCE[0]}"; exit 0 ;;
        *) echo "unknown option: $1" >&2; exit 2 ;;
    esac
    shift
done

TMP="$(mktemp -d)"
FAILED=0
step() { printf '\033[36m==> %s\033[0m\n' "$*"; }
pass() { printf '  ok    %s\n' "$*"; }
bad() {  # bad WHAT [DETAIL]; also an error annotation in GitHub Actions (the job log is not readable without a login)
    printf '  FAIL  %s\n' "$1" >&2; [ -z "${2:-}" ] || printf '%s\n' "$2" | tail -n 15 >&2
    FAILED=$((FAILED + 1))
    if [ "${GITHUB_ACTIONS:-}" = true ]; then
        local msg="$1${2:+: $(printf '%s' "$2" | tail -n 6 | tr '\n' ' ')}"
        echo "::error title=upgrade test::${msg:0:700}"
    fi
}

# Everything the run creates is named pgupgrade-<pid>[-...]. A killed run (SIGKILL skips the trap) leaves its
# containers behind, so each run first removes those of runs whose process is gone.
cleanup() {
    local rc=$?
    local name
    for name in $("$CT" ps -a --format '{{.Names}}' 2>/dev/null | grep -E "^$ID(-|$)"); do "$CT" rm -f -v "$name" >/dev/null 2>&1; done
    "$CT" network rm "$ID" >/dev/null 2>&1
    for name in $("$CT" volume ls --format '{{.Name}}' 2>/dev/null | grep -E "^$ID(-|$)"); do "$CT" volume rm -f "$name" >/dev/null 2>&1; done
    [ "$BUILT" = 1 ] && "$CT" rmi -f "$IMAGE" >/dev/null 2>&1
    rm -rf "$TMP"
    crash_check_end "$rc" || rc=$?
    exit "$rc"
}
trap cleanup EXIT
trap 'exit 130' INT TERM
sweep_stale() {
    local name pid
    for name in $( { "$CT" ps -a --format '{{.Names}}'; "$CT" network ls --format '{{.Name}}'; \
                     "$CT" volume ls --format '{{.Name}}'; } 2>/dev/null | grep -E '^pgupgrade-[0-9]+(-.*)?$' | sort -u); do
        pid="${name#pgupgrade-}"; pid="${pid%%-*}"
        [ "$pid" = "$$" ] || kill -0 "$pid" 2>/dev/null && continue
        "$CT" rm -f -v "$name" >/dev/null 2>&1; "$CT" network rm "$name" >/dev/null 2>&1; "$CT" volume rm -f "$name" >/dev/null 2>&1
    done
}
sweep_stale

# A killed `podman run` leaves its container running; podman stops each container itself after this long.
backstop=()
[ "$(basename "$CT")" = podman ] && backstop=(--timeout "${PENGUMON_TEST_TIMEOUT:-900}")
# The compose file's limits (mem_limit 512m, pids_limit 256), and no swap.
limits=(--memory 512m --memory-swap 512m --pids-limit 256 "${TEST_CPU_ARGS[@]}")

VERSION="$(sed -n 's/^__version__ = "\(.*\)"$/\1/p' "$ROOT/src/pengumon/__init__.py")"
[ -n "$VERSION" ] || { echo "no __version__ in src/pengumon/__init__.py" >&2; exit 2; }
OLDEST="$(tr -d '[:space:]' < "$ROOT/scripts/oldest-supported-release")"
[ -n "$OLDEST" ] || { echo "scripts/oldest-supported-release is empty" >&2; exit 2; }

previous_release() {  # the newest published release that is not this version
    local v=""
    if command -v gh >/dev/null 2>&1; then
        v="$(gh release list --repo "$REPO" --exclude-drafts --exclude-pre-releases --limit 20 --json tagName --jq '.[].tagName' 2>/dev/null \
            | sed 's/^v//' | grep -vxF "$VERSION" | head -n 1)"
    fi
    [ -n "$v" ] || v="$(git -C "$ROOT" tag --list 'v[0-9]*' --sort=-v:refname 2>/dev/null | sed 's/^v//' | grep -vxF "$VERSION" | head -n 1)"
    printf '%s' "$v"
}
resolve() {
    case "$1" in
        oldest) printf '%s' "$OLDEST" ;;
        previous) previous_release ;;
        *) printf '%s' "${1#v}" ;;
    esac
}
[ ${#FROM[@]} -gt 0 ] || FROM=(previous oldest)
STARTS=()
for f in "${FROM[@]}"; do
    v="$(resolve "$f")"
    [ -n "$v" ] || { echo "no $f release found" >&2; exit 2; }
    [ "$v" = "$VERSION" ] && { echo "note: $f release is this version ($VERSION); nothing to upgrade from, skipped"; continue; }
    case " ${STARTS[*]:-} " in *" $v "*) ;; *) STARTS+=("$v") ;; esac
done
[ ${#STARTS[@]} -gt 0 ] || { echo "nothing to test" >&2; exit 0; }

if [ -z "$IMAGE" ]; then
    IMAGE="localhost/pengumon-upgrade:$$"
    step "Building $IMAGE ${BUILD_ARGS[*]:-(from source)}"
    BUILT=1
    if [ "$(basename "$CT")" = podman ]; then
        # Builder stages first, tagged and labelled per work tree (no orphan stage images); then the image itself, labelled
        # too, so a run killed before its cleanup leaves one that the next build of this tree removes.
        { build_test_stages pengumon-upgrade "$ROOT" Dockerfile "$STAGES" "${BUILD_ARGS[@]}" \
            && build_test_image pengumon-upgrade "$ROOT" Dockerfile "${BUILD_ARGS[@]}"; } >"$TMP/build.log" 2>&1 \
            || { tail -30 "$TMP/build.log"; echo "build failed" >&2; exit 1; }
        IMAGE="$built"
    else
        "$CT" build "${BUILD_ARGS[@]}" -t "$IMAGE" "$ROOT" >"$TMP/build.log" 2>&1 || { tail -30 "$TMP/build.log"; echo "build failed" >&2; exit 1; }
    fi
fi

# Targets that answer (loopback) and nothing else, so the probes write samples without a network. Readable by uid 10001.
cat >"$TMP/config.yaml" <<'YAML'
prober: {interval_seconds: 1.0}
targets:
  - {id: t_local, name: "Local", category: local, address: "127.0.0.1", enabled: true}
  - {id: t_gateway, name: "Gateway", category: gateway, address: "127.0.0.1", enabled: true}
  - {id: t_public, name: "Public", category: public, address: "127.0.0.1", enabled: true}
YAML
chmod 644 "$TMP/config.yaml"
"$CT" network create "$ID" >/dev/null || exit 1

# run_app NAME IMAGE VOLUME: the flags of compose.release.yaml, on the private network instead of the host's
run_app() {
    "$CT" run -d "${backstop[@]}" "${limits[@]}" --name "$1" --network "$ID" --cap-drop ALL --cap-add NET_RAW \
        --read-only --tmpfs /tmp:size=64m -v "$3:/app/data" -v "$TMP/config.yaml:/app/config.yaml:ro" \
        -e PENGUMON_HOST=0.0.0.0 -e PENGUMON_PORT=8000 "$2" >/dev/null
}
wait_for() {  # wait_for SECONDS COMMAND...
    local end=$((SECONDS + $1)); shift
    until "$@" >/dev/null 2>&1; do [ $SECONDS -lt $end ] || return 1; sleep 0.5; done
}
running() { [ "$("$CT" inspect -f '{{.State.Running}}' "$1" 2>/dev/null)" = true ]; }
health_ok() { "$CT" exec "$1" curl -s -m 2 http://127.0.0.1:8000/api/health | grep -q '"status":"ok"'; }
# "<schema version> <samples> <oldest sample time> <settings revisions>" of the database, read-only
db_state() {
    "$CT" exec "$1" python -c 'import sqlite3
db = sqlite3.connect("file:/app/data/pengumon.db?mode=ro", uri=True)
version = db.execute("PRAGMA user_version").fetchone()[0]
samples, first = db.execute("SELECT COUNT(*), COALESCE(MIN(ts), 0) FROM samples").fetchone()
revisions = db.execute("SELECT COUNT(*) FROM settings_versions").fetchone()[0]
print(version, samples, first, revisions)'
}
has_data() { local s; s="$(db_state "$1" 2>/dev/null)" || return 1; set -- $s; [ "$2" -ge 1 ] && [ "$4" -ge 1 ]; }

upgrade_from() {
    local old="$1" vol="$ID-$1" oldc="$ID-old-$1" newc="$ID-new-$1" start before after latest logs errors
    step "Upgrade from $old to $VERSION"
    "$CT" volume create "$vol" >/dev/null || return 1
    if ! "$CT" image exists "$REGISTRY:$old" 2>/dev/null; then
        "$CT" pull -q "$REGISTRY:$old" >/dev/null 2>"$TMP/pull.log" || { bad "the image $REGISTRY:$old can be pulled" "$(cat "$TMP/pull.log")"; return 1; }
    fi
    run_app "$oldc" "$REGISTRY:$old" "$vol" || { bad "release $old starts"; return 1; }
    wait_for 60 health_ok "$oldc" || { bad "release $old answers /api/health" "$("$CT" logs --tail 10 "$oldc" 2>&1)"; return 1; }
    wait_for 60 has_data "$oldc" || { bad "release $old stores probe samples and a settings revision" "$(db_state "$oldc" 2>&1)"; return 1; }
    before="$(db_state "$oldc")" || { bad "release $old's database can be read"; return 1; }
    pass "release $old runs and stored data (schema, samples, oldest sample, settings revisions: $before)"
    "$CT" stop -t 20 "$oldc" >/dev/null 2>&1
    "$CT" rm -f "$oldc" >/dev/null 2>&1

    run_app "$newc" "$IMAGE" "$vol" || { bad "this build starts on the volume of release $old"; return 1; }
    if wait_for 60 health_ok "$newc"; then pass "this build starts and /api/health is ok"
    else bad "this build answers /api/health on the volume of release $old" "$("$CT" logs --tail 15 "$newc" 2>&1)"; return 1; fi
    case "$("$CT" exec "$newc" curl -s -m 2 http://127.0.0.1:8000/api/health)" in
        *"\"version\":\"$VERSION\""*) pass "/api/health reports version $VERSION" ;; *) bad "/api/health reports version $VERSION" ;;
    esac
    wait_for 30 has_data "$newc" || bad "the upgraded database can be read" "$(db_state "$newc" 2>&1)"
    after="$(db_state "$newc" 2>&1)"
    latest="$("$CT" exec "$newc" python -c 'from pengumon.db.migrations import LATEST_VERSION; print(LATEST_VERSION)' 2>&1)"
    set -- $before; local v0="$1" n0="$2" t0="$3" r0="$4"
    set -- $after
    [ "$1" = "$latest" ] && pass "the schema went from v$v0 to v$1, this build's newest" || bad "the schema is v$1, not this build's v$latest (it was v$v0)"
    [ "${2:-0}" -ge "$n0" ] && pass "the $n0 probe sample(s) of release $old are kept ($2 now)" || bad "probe samples went from $n0 to ${2:-?}"
    [ "${3:-0}" = "$t0" ] && pass "its oldest sample is still the oldest" || bad "the oldest sample changed from $t0 to ${3:-?}"
    [ "${4:-0}" -ge "$r0" ] && pass "its $r0 settings revision(s) are kept (${4} now)" || bad "settings revisions went from $r0 to ${4:-?}"
    "$CT" stop -t 20 "$newc" >/dev/null 2>&1
    logs="$("$CT" logs "$newc" 2>&1)"
    errors="$(printf '%s\n' "$logs" | grep -v 'uvicorn.access' | grep -E 'ERROR|CRITICAL|Traceback|Exception' | head -n 10)"
    if [ -z "$errors" ]; then pass "nothing in its log is an error"; else bad "nothing in the log of this build on the data of $old is an error" "$errors"; fi
    "$CT" rm -f -v "$newc" >/dev/null 2>&1
    "$CT" volume rm -f "$vol" >/dev/null 2>&1
}

for start in "${STARTS[@]}"; do upgrade_from "$start"; done
echo
if [ "$FAILED" = 0 ]; then echo "upgrade test passed (from ${STARTS[*]} to $VERSION)"; else echo "upgrade test FAILED ($FAILED check(s))" >&2; fi
exit $((FAILED > 0))
