"""The device lab's check (scripts/device-lab.sh check): asks a running Pengumon (argv[1], its base URL) how each lab
device reads, through the same API the dashboard uses, and compares that with EXPECTED. Prints one line per device
and exits 1 when any differs. Standard library only."""

import json
import sys
import time
import urllib.error
import urllib.request

# device id -> what must hold: the status, the error kind, and which figures are there (True) or missing (False).
EXPECTED = {
    # a fresh OpenWrt: root has no password and none is saved; root's ACL has no /proc/stat (no CPU %)
    "owrt_fresh": {"status": "healthy", "wan": True, "mem": True, "cpu": False},
    # root with its password, on the router that has docs/devices.md's ACL file: root's `read '*'` takes it in, so
    # CPU % too (as the docs say)
    "owrt_root": {"status": "healthy", "wan": True, "mem": True, "cpu": True},
    # the read-only login docs/devices.md sets up: everything, CPU % from the second poll on
    "owrt_readonly": {"status": "healthy", "wan": True, "mem": True, "cpu": True},
    # a wrong password: sign-in refused, said as such
    "owrt_wrong_password": {"status": "error", "error_kind": "auth"},
    "snmp_v2c": {"status": "healthy", "wan": True, "mem": True, "cpu": True},
    "snmp_v3": {"status": "healthy", "wan": True, "mem": True, "cpu": True},
    # the LAN's own router over UPnP (left out when the lab found none): WAN counters only
    "upnp_router": {"status": "healthy", "wan": True},
}
FIGURES = {"wan": "wan_rx_bytes", "mem": "mem_usage_pct", "cpu": "cpu_usage_pct"}


def get(base: str, path: str):
    with urllib.request.urlopen(base + path, timeout=10) as answer:
        return json.load(answer)


def reading(device: dict, detail: dict) -> dict:
    """What a device shows: its status, error kind, and which figures are there."""
    got = {"status": device.get("status"), "error_kind": device.get("error_kind")}
    for name, field in FIGURES.items():
        got[name] = detail.get(field) is not None
    return got


def differences(want: dict, got: dict) -> list:
    return [f"{k}: {got.get(k)!r}, wanted {v!r}" for k, v in want.items() if got.get(k) != v]


def main(base: str, wait_s: float = 60.0, every_s: float = 0.5) -> int:
    """Asks every `every_s` until each device shows what EXPECTED says (CPU % needs a second poll; a device may still
    be starting), or `wait_s` has passed; then reports what each device shows."""
    start = time.monotonic()
    deadline = start + wait_s
    took = {}  # device id -> seconds until it first showed what EXPECTED says
    while True:
        devices = {d["id"]: d for d in get(base, "/api/devices")}
        details = {i: get(base, f"/api/devices/{i}") for i in devices if devices[i].get("last_poll")}
        pending = [i for i, want in EXPECTED.items() if i in devices and
                   (i not in details or differences(want, reading(devices[i], details[i])))]
        for i in EXPECTED:
            if i in devices and i not in pending and i not in took:
                took[i] = time.monotonic() - start
        if not pending or time.monotonic() > deadline:
            break
        time.sleep(every_s)
    failures = 0
    for device_id, want in EXPECTED.items():
        device = devices.get(device_id)
        if device is None:
            print(f"  -   {device_id:20} not in this lab")
            continue
        got = reading(device, details.get(device_id) or {})
        wrong = differences(want, got)
        shown = ", ".join(f"{n} {'yes' if got[n] else 'no'}" for n in FIGURES)
        why = f" ({device.get('error_message')})" if device.get("error_message") else ""
        after = f" [{took[device_id]:.1f} s]" if not wrong and device_id in took else ""
        print(f"  {'ok ' if not wrong else 'BAD'} {device_id:20} {device['kind']:16} {got['status'] or 'not read':6} "
              f"{shown}{after}{why}")
        for line in wrong:
            print(f"        {line}")
        failures += bool(wrong)
    return 1 if failures else 0

if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1].rstrip("/")))
    except urllib.error.URLError as e:
        print(f"Pengumon at {sys.argv[1]} did not answer: {e}", file=sys.stderr)
        sys.exit(2)
