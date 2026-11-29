# Sourced by scripts/test.sh and scripts/test-ui.sh. Builds a test image so that each run leaves no orphan behind.
#
# Every build re-points a tag and orphans the image it pointed to (a "dangling" image: a few hundred MB of layers per
# source change, for ever). So the tag is per work tree (this checkout's path), not shared by all of them, the image
# carries a label with the same key, and after a successful build the work tree's previous images are removed.
# Only images with this work tree's label are touched, so a build in another work tree running at the same time is
# never affected; and of those, only images of the same name (label pengumon.test-image), so building the device lab's
# image does not throw away the unit tests' and the other way round. Images from before that label count as any name.
# An image still used by a container refuses to go ("in use"): that error is ignored. Layers shared with the new image
# stay, so the layer cache works as before.
#
# The image also records the work tree's path (label pengumon.test-root). A work tree that has been deleted can never
# build again to remove its own images, so each build also removes the test images whose recorded work tree no longer
# exists (only an absolute path under $HOME; anything else is left alone). Images built before that label existed
# cannot be attributed and are left alone.
#
# build_test_image <name> <root> <dockerfile> [extra build args...]  sets $built to the new image id; returns 1 when the
# build fails (also where `set -e` does not apply, as inside `retry` or `if`), leaving the old images alone.
build_test_image() {
    local name="$1" root="$2" dockerfile="$3" key iid id image new gone
    shift 3
    key="$(printf %s "$root" | sha1sum | cut -c1-12)"
    iid="$(mktemp)"
    # APT_REFRESH: the date, so the apt-get upgrade layer is rebuilt once a day (Dockerfile)
    podman build -q --iidfile "$iid" --label "pengumon.test-tree=$key" --label "pengumon.test-image=$name" --label "pengumon.test-root=$root" --build-arg "APT_REFRESH=$(date -u +%Y-%m-%d)" "$@" \
        -f "$root/$dockerfile" \
        -t "localhost/$name:$key" "$root" >/dev/null || { rm -f "$iid"; return 1; }
    built="$(cat "$iid")"; rm -f "$iid"
    [ -n "$built" ] || return 1
    new="${built#sha256:}"
    while read -r id image; do
        [ -n "$id" ] && [ "${id#sha256:}" != "$new" ] || continue
        [ -z "$image" ] || [ "$image" = "<no value>" ] || [ "$image" = "$name" ] || continue
        podman rmi "$id" >/dev/null 2>&1 || true
    done < <(podman images --filter "label=pengumon.test-tree=$key" \
        --format '{{.ID}} {{index .Labels "pengumon.test-image"}}' --no-trunc 2>/dev/null)
    # Images of deleted work trees
    podman images --filter "label=pengumon.test-root" \
        --format '{{.ID}} {{index .Labels "pengumon.test-root"}}' --no-trunc 2>/dev/null |
    while read -r id gone; do
        case "$gone" in "$HOME"/*) ;; *) continue ;; esac
        [ -d "$gone" ] || podman rmi "$id" >/dev/null 2>&1 || true
    done
    return 0
}

# remove_test_images <name> <root>  removes this work tree's images of that name (the end of a throwaway use, such as
# the device lab's `down`). Not -f: an image a container still uses stays.
remove_test_images() {
    local name="$1" root="$2" key id image
    key="$(printf %s "$root" | sha1sum | cut -c1-12)"
    while read -r id image; do
        [ "$image" = "$name" ] || continue
        podman rmi "$id" >/dev/null 2>&1 || true
    done < <(podman images --filter "label=pengumon.test-tree=$key" \
        --format '{{.ID}} {{index .Labels "pengumon.test-image"}}' --no-trunc 2>/dev/null)
    return 0
}

# A multi-stage build (Dockerfile: build -> wheel-built -> wheel -> runtime) also keeps each builder stage's last image,
# untagged and with no label (--label reaches only the final image), and nothing builds on it, so it is an orphan from
# the start and removing the final image never removes it. So each builder stage is built first on its own (--target),
# through build_test_image: its plain image becomes the parent of the labelled, tagged one
# (localhost/<name>-<stage>:<key>), the main build then takes the stage from the cache, and the next build (or the
# stale-tree sweep) removes the old stage images with the rest. Podman only (CONTAINER=docker keeps its old path).
# build_test_stages <name> <root> <dockerfile> "<stage> ..." [extra build args...]  (builder stages only, in order)
build_test_stages() {
    local name="$1" root="$2" dockerfile="$3" stages="$4" stage
    shift 4
    for stage in $stages; do
        build_test_image "$name-$stage" "$root" "$dockerfile" --target "$stage" "$@" || return 1
    done
}

# Test containers yield the CPU to everything else on the host (the live apps, the network monitor) when the machine
# is busy, and run at full speed when it is not: a low CPU weight, not a cap. 256 shares = cgroup cpu.weight ~10 (the
# default is 100). Override with PENGUMON_TEST_CPU_SHARES.
TEST_CPU_ARGS=(--cpu-shares "${PENGUMON_TEST_CPU_SHARES:-256}")
