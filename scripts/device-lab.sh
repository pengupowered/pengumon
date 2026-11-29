#!/usr/bin/env bash
# The device lab: real device software in containers, read by this work tree's Pengumon through the drivers and the API
# the dashboard uses, for the drivers whose devices the maintainer does not own (docs/testing.md, "The device lab").
#   scripts/device-lab.sh up      start the lab devices (pulls and builds their images the first time)
#   scripts/device-lab.sh check   start them if they are not up, run Pengumon against them and check every device
#                                 (tests/lab/check.py); exit 1 on a difference. LAB_KEEP=1 leaves Pengumon running at
#                                 http://127.0.0.1:18000 afterwards (only lab devices: what a household with these
#                                 devices sees), until `down`. CI runs `check` with LAB_UPNP=0 (.github/workflows/ci.yml).
#   scripts/device-lab.sh down    remove the lab's containers, network and Pengumon
# The devices (all on the private lab network 10.89.77.0/24, published on 127.0.0.1 only):
#   OpenWrt 24.10.4 (the openwrt/rootfs image: procd, rpcd, uhttpd with ubus, LuCI), twice: "fresh" (root without a
#   password, as a new router) and "set up" (root with a password, and the read-only `pengumon` login of
#   docs/devices.md, its ACL taken from the docs themselves). Read as owrt_fresh, owrt_root, owrt_readonly and
#   owrt_wrong_password. Their settings are copied in before they boot (openwrt_files): changed while the router was
#   still on its first boot, they were sometimes overwritten by its defaults and the router stopped answering.
#   net-snmp (tests/lab/snmpd.Containerfile): SNMPv2c and SNMPv3 authPriv, read as snmp_v2c and snmp_v3.
#   The LAN's own router over UPnP (upnp_router), when one answers an SSDP search for an Internet Gateway Device:
#   read-only (byte counters and uptime). LAB_UPNP=0 leaves it out; LAB_UPNP_URL=http://host sets it.
# Pengumon runs from a small image of this work tree's source on the runtime dependencies (tests/lab/app.Containerfile).
# Nothing in the lab comes from the network it runs on, except the UPnP router when LAB_UPNP is not 0.
# Lab-only passwords below: they guard nothing (the containers answer only on 127.0.0.1).
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
. "$ROOT/scripts/lib-test-image.sh"   # build_test_image (this tree's labelled app image), remove_test_images, TEST_CPU_ARGS
NET=pengumon-lab
SUBNET=10.89.77.0/24
OPENWRT_IMAGE=docker.io/openwrt/rootfs:x86-64-24.10.4
SNMP_IMAGE=localhost/pengumon-lab-snmpd:2
APP_IMAGE=pengumon-lab-app
APP=pengumon-lab-app
APP_PORT=18000
# Memory caps (no swap), a few times what each was measured to use (2026-11-21: OpenWrt 22 MB, snmpd 4 MB, Pengumon
# 94 MB with its /tmp): a runaway ends in an out-of-memory kill inside the lab, never on the host.
CAP_OPENWRT=64m CAP_SNMP=32m CAP_APP=256m
# name, address, published port, mode
OPENWRTS=("pengumon-lab-owrt-fresh 10.89.77.11 18101 fresh" "pengumon-lab-owrt 10.89.77.12 18102 set-up")
SNMP=(pengumon-lab-snmp 10.89.77.13 18161)

say() { printf '\033[36m==> %s\033[0m\n' "$*"; }

# Runs "$@" up to three times, 5 and 10 s apart: a registry or mirror that fails once is not a failed lab.
retry() {
    local i
    for i in 1 2 3; do
        "$@" && return 0
        [ "$i" = 3 ] || { say "Failed, trying again in $((i * 5)) s: $*"; sleep $((i * 5)); }
    done
    return 1
}

pull() { podman image exists "$1" || { say "Pulling $1"; retry podman pull -q "$1" >/dev/null; }; }

# docs/devices.md's ACL for the read-only login, as the docs give it (so the lab checks the docs too)
docs_acl() {
    python3 - "$ROOT/docs/devices.md" <<'PY'
import re, sys
text = open(sys.argv[1], encoding="utf-8").read()
part = text[text.index("**Set up a read-only user**"):]
print(re.search(r"```json\n(.*?)```", part, re.S).group(1), end="")
PY
}

# The files an OpenWrt container gets before it boots, as a tree under directory $1 (etc/..., lib/..., usr/...), from
# the image's own files in directory $2 (shadow, rpcd, 00_preinit.conf): $3 its lab address, $4 "fresh" or "set-up".
openwrt_files() {
    local dir="$1" image="$2" address="$3" mode="$4"
    mkdir -p "$dir/etc/config" "$dir/lib/preinit" "$dir/usr/share/rpcd/acl.d"
    # Boot time, as an image builder sets it: the "press f for failsafe mode" wait at its least (1 s, from 4), and a
    # wireless config (empty: no radios), without which the boot waits a second for one.
    sed 's/^fs_failsafe_wait_timeout=.*/fs_failsafe_wait_timeout=1/' "$image/00_preinit.conf" \
        > "$dir/lib/preinit/00_preinit.conf"
    : > "$dir/etc/config/wireless"
    chmod 644 "$dir/lib/preinit/00_preinit.conf" "$dir/etc/config/wireless"
    # The container's one port is the WAN (static, the address podman gives it), so the driver has WAN counters; the
    # LAN bridge has no port. With /etc/config/network present, the first boot's config_generate leaves it alone.
    cat > "$dir/etc/config/network" <<EOF
config interface 'loopback'
	option device 'lo'
	option proto 'static'
	option ipaddr '127.0.0.1'
	option netmask '255.0.0.0'

config device
	option name 'br-lan'
	option type 'bridge'

config interface 'lan'
	option device 'br-lan'
	option proto 'static'
	option ipaddr '192.168.1.1'
	option netmask '255.255.255.0'
	option ip6assign '60'

config interface 'wan'
	option device 'eth0'
	option proto 'static'
	option ipaddr '$address'
	option netmask '255.255.255.0'
EOF
    chmod 644 "$dir/etc/config/network"
    if [ "$mode" = "set-up" ]; then
        # root's system password, which rpcd's `$p$root` login checks; then the read-only login of docs/devices.md
        sed "s|^root:[^:]*:|root:$(openssl passwd -1 labroot):|" "$image/shadow" > "$dir/etc/shadow"
        cp "$image/rpcd" "$dir/etc/config/rpcd"
        printf '\nconfig login\n\toption username pengumon\n\toption password %s\n\tlist read pengumon\n' \
            "$(openssl passwd -1 labpass)" >> "$dir/etc/config/rpcd"
        docs_acl > "$dir/usr/share/rpcd/acl.d/pengumon.json"
        chmod 600 "$dir/etc/shadow" "$dir/etc/config/rpcd"
        chmod 644 "$dir/usr/share/rpcd/acl.d/pengumon.json"
    fi
}

# The SNMP agent's tag is bumped when its Containerfile changes (pengumon-lab-snmpd:1 -> :2); the old tags would stay for
# ever. Removes every other localhost/pengumon-lab-snmpd:* tag, unless a container still uses it (rmi refuses those too).
remove_old_snmp_images() {
    local tag used
    used="$(podman ps -a --format '{{.Image}}' 2>/dev/null)"
    for tag in $(podman images --format '{{.Repository}}:{{.Tag}}' 2>/dev/null | grep '^localhost/pengumon-lab-snmpd:'); do
        [ "$tag" != "$SNMP_IMAGE" ] || continue
        printf '%s\n' "$used" | grep -qxF "$tag" && continue
        podman rmi "$tag" >/dev/null 2>&1 || true
    done
}

# Creates and starts the lab devices without waiting for them to boot (ready waits).
start() {
    podman network exists "$NET" || podman network create --subnet "$SUBNET" "$NET" >/dev/null
    pull "$OPENWRT_IMAGE"
    if ! podman image exists "$SNMP_IMAGE"; then
        pull "$(sed -n 's/^FROM //p' "$ROOT/tests/lab/snmpd.Containerfile")"
        say "Building the SNMP agent"
        retry podman build -q -t "$SNMP_IMAGE" -f "$ROOT/tests/lab/snmpd.Containerfile" "$ROOT/tests/lab" >/dev/null
    fi
    remove_old_snmp_images
    local spec name address port mode work image files
    work="$(mktemp -d)"; image="$work/image"; mkdir "$image"
    for spec in "${OPENWRTS[@]}"; do
        read -r name address port mode <<< "$spec"
        podman rm -f -t 0 "$name" >/dev/null 2>&1 || true
        say "OpenWrt ($mode) at 127.0.0.1:$port"
        # NET_ADMIN inside the container's own network namespace: netifd configures its WAN interface there
        podman create --name "$name" --network "$NET" --ip "$address" -p "127.0.0.1:$port:80" \
            --memory "$CAP_OPENWRT" --memory-swap "$CAP_OPENWRT" --cap-add NET_ADMIN "$OPENWRT_IMAGE" /sbin/init >/dev/null
        if [ ! -f "$image/shadow" ]; then
            podman cp "$name:/etc/shadow" "$image/shadow"
            podman cp "$name:/etc/config/rpcd" "$image/rpcd"
            podman cp "$name:/lib/preinit/00_preinit.conf" "$image/00_preinit.conf"
        fi
        files="$work/$mode"
        openwrt_files "$files" "$image" "$address" "$mode"
        # one copy: the files only (no directory entries, which would change the directories' own modes), owned by root
        (cd "$files" && find . -type f -printf '%P\n' | tar -c --owner=0 --group=0 --numeric-owner -T -) |
            podman cp - "$name:/"
        podman start "$name" >/dev/null
    done
    rm -r -- "$work"
    read -r name address port <<< "${SNMP[*]}"
    podman rm -f -t 0 "$name" >/dev/null 2>&1 || true
    say "SNMP agent at 127.0.0.1:$port/udp"
    podman run -d --name "$name" --network "$NET" --ip "$address" -p "127.0.0.1:$port:1161/udp" \
        --memory "$CAP_SNMP" --memory-swap "$CAP_SNMP" "$SNMP_IMAGE" >/dev/null
}

# Waits until each OpenWrt has booted: its WAN up and its web server answering (60 s at most).
ready() {
    local spec name address port mode deadline
    for spec in "${OPENWRTS[@]}"; do
        read -r name address port mode <<< "$spec"
        deadline=$((SECONDS + 60))
        until podman exec "$name" ubus call network.interface.wan status 2>/dev/null | grep -q '"up": true' &&
              curl -sf -o /dev/null --max-time 2 "http://127.0.0.1:$port/"; do
            if [ "$SECONDS" -ge "$deadline" ]; then
                echo "OpenWrt ($mode) did not come up in 60 s; the end of its log:" >&2
                podman exec "$name" logread 2>&1 | tail -30 >&2
                return 1
            fi
            sleep 0.2
        done
    done
    say "Lab is up"
}

up() { start; ready; }

upnp_url() {
    if [ "${LAB_UPNP:-1}" = "0" ]; then return; fi
    if [ -n "${LAB_UPNP_URL:-}" ]; then echo "$LAB_UPNP_URL"; return; fi
    # the first Internet Gateway Device that answers an SSDP search on the LAN: its host
    python3 - <<'PY'
import re, socket, time
msg = ("M-SEARCH * HTTP/1.1\r\nHOST: 239.255.255.250:1900\r\nMAN: \"ssdp:discover\"\r\nMX: 2\r\n"
       "ST: urn:schemas-upnp-org:device:InternetGatewayDevice:1\r\n\r\n").encode()
s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); s.settimeout(1.0)
s.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 2)
s.sendto(msg, ("239.255.255.250", 1900))
end = time.time() + 3
while time.time() < end:
    try:
        data, (host, _) = s.recvfrom(4096)
    except socket.timeout:
        continue
    if re.search(rb"(?im)^location:\s*http://", data):
        print(f"http://{host}")
        break
PY
}

config() {
    local upnp="$1"
    cat <<EOF
# The device lab's Pengumon (scripts/device-lab.sh): only lab devices, one target (loopback), nothing else probed.
# The lab devices are read every second instead of their drivers' 10 s: CPU % needs two readings at least 2 s apart
# (pengumon.drivers.common.CPU_MIN_INTERVAL_SECONDS) and the check waits for it; read every 2 s, the second reading
# often lands just short of 2 s and the percentage comes 2 s later.
targets:
  - {id: loopback, name: "This host", category: local, address: 127.0.0.1}
dns_probes: []
discovery: {background: false}
devices:
  - {id: owrt_fresh, driver: openwrt, url: "http://127.0.0.1:18101", poll_interval_seconds: 1}
  - {id: owrt_root, driver: openwrt, url: "http://127.0.0.1:18102", poll_interval_seconds: 1}
  - {id: owrt_readonly, driver: openwrt, url: "http://127.0.0.1:18102", username: pengumon, poll_interval_seconds: 1}
  - {id: owrt_wrong_password, driver: openwrt, url: "http://127.0.0.1:18102", poll_interval_seconds: 1}
  - {id: snmp_v2c, driver: snmp, url: "snmp://127.0.0.1:18161", poll_interval_seconds: 1}
  - {id: snmp_v3, driver: snmp, url: "snmp://127.0.0.1:18161", username: labv3, options: {version: "3"}, poll_interval_seconds: 1}
EOF
    if [ -n "$upnp" ]; then echo "  - {id: upnp_router, driver: upnp_igd, url: \"$upnp\"}"; fi
}

check() {
    # The devices boot while Pengumon's image builds.
    local started=0
    if ! podman container exists pengumon-lab-owrt; then start; started=1; fi
    local python_image; python_image="$(sed -n 's/^ARG PYTHON_IMAGE=//p' "$ROOT/Dockerfile")"
    pull "$python_image"
    say "Building Pengumon (this work tree)"
    retry build_test_image "$APP_IMAGE" "$ROOT" tests/lab/app.Containerfile --build-arg "PYTHON_IMAGE=$python_image"
    if [ "$started" = 1 ]; then ready; fi
    local upnp work; upnp="$(upnp_url)"; work="$(mktemp -d)"
    # Whatever happens from here (a failed check, an interrupt), Pengumon's container, its config and its image go,
    # unless LAB_KEEP=1 asked to keep it; the devices stay until `down`.
    LAB_WORK="$work"; trap check_cleanup EXIT; trap 'exit 130' INT TERM
    if [ -n "$upnp" ]; then say "UPnP router: $upnp"; else say "No UPnP router (left out)"; fi
    config "$upnp" > "$work/config.yaml"; chmod a+r "$work/config.yaml"
    podman rm -f -t 0 "$APP" >/dev/null 2>&1 || true
    # a backstop for a killed script (SIGKILL skips the trap): podman stops the container itself after this long
    local backstop=(); [ "${LAB_KEEP:-0}" = "1" ] || backstop=(--timeout 1800)
    say "Pengumon (this work tree) at http://127.0.0.1:$APP_PORT"
    # The host's network: the lab's published ports and the LAN's router. Passwords as the environment gives them.
    podman run -d --name "$APP" --network host --user 10001:0 --cap-drop=ALL --cap-add=NET_RAW \
        --memory "$CAP_APP" --memory-swap "$CAP_APP" "${TEST_CPU_ARGS[@]}" "${backstop[@]}" \
        --security-opt no-new-privileges --read-only --tmpfs /tmp:rw,size=128m -v "$work/config.yaml:/lab/config.yaml:ro,Z" \
        -e HOME=/tmp -e PENGUMON_CONFIG=/lab/config.yaml -e PENGUMON_DATA=/tmp/data \
        -e PENGUMON_HOST=127.0.0.1 -e PENGUMON_PORT=$APP_PORT \
        -e PENGUMON_DEVICE_OWRT_ROOT_PASSWORD=labroot -e PENGUMON_DEVICE_OWRT_READONLY_PASSWORD=labpass \
        -e PENGUMON_DEVICE_OWRT_WRONG_PASSWORD_PASSWORD=not-the-password \
        -e PENGUMON_DEVICE_SNMP_V2C_PASSWORD=labcommunity -e PENGUMON_DEVICE_SNMP_V3_PASSWORD=labauthpass \
        -e PENGUMON_DEVICE_SNMP_V3_PRIVACY_PASSWORD=labprivpass \
        "$built" python -c "import sys; from pengumon.cli import main; sys.exit(main(['run']))" >/dev/null
    for _ in $(seq 300); do curl -sf "http://127.0.0.1:$APP_PORT/api/health" >/dev/null && break; sleep 0.2; done
    say "Checking every device"
    local status=0
    python3 "$ROOT/tests/lab/check.py" "http://127.0.0.1:$APP_PORT" || status=$?
    if [ "$status" != 0 ]; then echo "Pengumon's log (the end):" >&2; podman logs --tail 40 "$APP" >&2 2>&1 || true; fi
    # LAB_KEEP=1: Pengumon keeps running, so its config file (in the temp directory) stays too: a restart needs it
    # (check_cleanup, at exit, removes the rest)
    return "$status"
}

# At the end of `check`, also after a failure or an interrupt (the trap). The image goes after its container.
check_cleanup() {
    [ "${LAB_KEEP:-0}" != "1" ] || ! podman container exists "$APP" || return 0
    podman rm -f -t 0 "$APP" >/dev/null 2>&1 || true
    [ -z "${LAB_WORK:-}" ] || rm -rf -- "$LAB_WORK"
    remove_test_images "$APP_IMAGE" "$ROOT"
}

down() {
    podman rm -f -i -t 0 "$APP" "${SNMP[0]}" $(for s in "${OPENWRTS[@]}"; do echo "${s%% *}"; done) >/dev/null 2>&1 || true
    podman network rm "$NET" >/dev/null 2>&1 || true
    remove_test_images "$APP_IMAGE" "$ROOT"   # this tree's Pengumon image (a LAB_KEEP=1 run's)
    say "Lab removed (images kept: $OPENWRT_IMAGE and $SNMP_IMAGE, pulled or built once and reused)"
}

case "${1:-}" in
    up) up ;;
    check) check ;;
    down) down ;;
    *) sed -n '2,9p' "$0"; exit 2 ;;
esac
