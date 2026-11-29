#!/usr/bin/env bash
# Builds the browser test base image (localhost/ui-test-runner:1 unless UI_RUNNER_IMAGE says otherwise). The only step
# with network access: apt and the npm registry, through the hash-pinned lockfile. Podman by default; CONTAINER=docker
# works too.
set -euo pipefail
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
IMAGE="${UI_RUNNER_IMAGE:-localhost/ui-test-runner:1}"
CT="${CONTAINER:-podman}"
# The tag moves to the new image and the old one would be left untagged: remove it by the id this script saw (not -f: an
# image that a container or another image is built on stays).
old="$("$CT" image inspect --format '{{.Id}}' "$IMAGE" 2>/dev/null || true)"
"$CT" build -f "$DIR/Dockerfile" -t "$IMAGE" "$DIR"
new="$("$CT" image inspect --format '{{.Id}}' "$IMAGE")"
if [ -n "$old" ] && [ "$old" != "$new" ]; then "$CT" rmi "$old" >/dev/null 2>&1 || true; fi
echo "built $IMAGE"
