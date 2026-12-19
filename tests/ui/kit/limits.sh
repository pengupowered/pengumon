# Sourced by an app's scripts/test-ui.sh: how many browser runs go side by side, and the locked-down container they run in.
#   ui_limits <PREFIX> [most]   sets `workers`, `pytest_args` and `container_args` from these variables of the caller:
#     <PREFIX>_UI_WORKERS=<n>     runs at once (default 4, which suits a 4-vCPU CI runner, and 6 on a machine with 16 or more
#                                 cores; 1 or 0: one after another). `most` caps it.
#     <PREFIX>_TEST_CPUS=<n>      CPU cap (default 2 per worker, at most 10): the suite never takes a whole large machine. 0: none.
#     <PREFIX>_TEST_MEMORY=<size> memory cap, no swap (default 1g plus 800m per worker, for at least 2: each run is an app, Node
#                                 and a browser, and /tmp is a tmpfs, which counts too).
#     <PREFIX>_TEST_TIMEOUT=<s>   podman itself ends the container after this long (default 900), also when the script was
#                                 killed (a killed `podman run` leaves its container running otherwise).
ui_limits() {
    local prefix="$1" most="${2:-}" name cpus memory seconds room
    if [ "$(nproc)" -ge 16 ]; then workers=6; else workers=4; fi
    name="${prefix}_UI_WORKERS"; workers="${!name:-$workers}"
    if [ "$workers" -lt 1 ]; then workers=1; fi
    if [ -n "$most" ] && [ "$workers" -gt "$most" ]; then workers="$most"; fi
    pytest_args=()
    if [ "$workers" -gt 1 ]; then  # one run at a time, in the order the tests list them
        pytest_args=(-n "$workers" --dist load --maxschedchunk 1)
    fi
    room=$((workers > 1 ? workers : 2))
    name="${prefix}_TEST_MEMORY"; memory="${!name:-$((1024 + 800 * room))m}"
    name="${prefix}_TEST_TIMEOUT"; seconds="${!name:-900}"
    cpus=$((2 * workers > 10 ? 10 : 2 * workers))
    name="${prefix}_TEST_CPUS"; cpus="${!name:-$cpus}"
    container_args=(
        --rm --timeout "$seconds"
        --network none                        # the tests only use loopback inside the container; no route out
        --cap-drop=ALL                        # no Linux capabilities (the image's user is not root anyway)
        --security-opt no-new-privileges      # no privilege gain through setuid binaries
        --read-only                           # the root filesystem cannot change; only the tmpfs below can be written
        --tmpfs /tmp:rw,size=1g,nosuid,nodev,noexec  # pytest's folders, the app's data, screenshots, the browser's profile
        --memory "$memory" --memory-swap "$memory"   # equal: no swap
        --pids-limit "$((512 + 512 * room))"  # a browser takes some 200; at the limit none can start and its run hangs
        --shm-size 512m                       # /dev/shm for the browser's renderer; the 64m default is tight
    )
    if [ "$cpus" != 0 ]; then container_args+=(--cpus "$cpus"); fi
}
