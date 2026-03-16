#!/usr/bin/env python3
"""
Discover Zengge-2014 plugs on the local LAN.

Strategy:
- For each IP in a /24, attempt a TCP connection to port 5577.
- Send the Zengge "get state" command and look for a plausible reply.
- For any responding IP, look up the MAC address via `ip neigh show`.
- Print a JSON array of {ip, mac} objects on stdout.

Usage:
  python3 briturn_discover.py               # scan default 192.168.5.0/24
  python3 briturn_discover.py 192.168.1     # scan 192.168.1.0/24
"""

import json
import socket
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Dict, List, Optional, Set

from briturn_test import _zengge_get_state


DEFAULT_PREFIX = "192.168.5"  # adjust if needed
ZENGGE_PORT = 5577
# Shorter timeouts for faster scanning; we only need a quick yes/no.
CONNECT_TIMEOUT = 0.2
RECV_TIMEOUT = 0.2
MAX_WORKERS = 32


def _all_hosts(prefix: str) -> List[str]:
    """Return all candidate IPs in prefix.1-254."""
    return [f"{prefix}.{last}" for last in range(1, 255)]


def _ping_sweep(prefix: str) -> None:
    """Lightweight parallel ping sweep to warm ARP table."""
    cmd = (
        "for i in $(seq 1 254); do "
        f"ping -c1 -W1 {prefix}.$i >/dev/null 2>&1 & "
        "done; wait"
    )
    subprocess.run(["bash", "-lc", cmd], check=False)


def _live_hosts_from_arp(prefix: str) -> Set[str]:
    """Return set of IPs in this prefix that appear in `ip neigh`."""
    try:
        out = subprocess.run(
            ["ip", "neigh", "show"],
            capture_output=True,
            text=True,
            check=False,
        ).stdout
    except Exception:
        return set()

    live: Set[str] = set()
    for line in out.splitlines():
        parts = line.split()
        if not parts:
            continue
        ip = parts[0]
        if ip.startswith(prefix + "."):
            live.add(ip)
    return live


def send_query(ip: str) -> bool:
    """Send Zengge get-state command to ip:5577, return True if it looks valid."""
    cmd = _zengge_get_state()
    try:
        with socket.create_connection((ip, ZENGGE_PORT), timeout=CONNECT_TIMEOUT) as s:
            s.settimeout(RECV_TIMEOUT)
            s.sendall(cmd)
            # small pause to let device respond
            time.sleep(0.05)
            resp = s.recv(64)
    except (socket.timeout, OSError):
        return False

    if not resp or len(resp) < 6:
        return False

    # Very loose validation: Zengge devices typically respond with 0x81 ... 0x8a/0x8b, etc.
    # We just check the first byte matches the query command's first byte.
    return resp[0] == cmd[0]


def arp_mac_for_ip(ip: str) -> Optional[str]:
    """Return MAC address for IP from `ip neigh show`, or None."""
    try:
        out = subprocess.run(
            ["ip", "neigh", "show", ip],
            capture_output=True,
            text=True,
            check=False,
        ).stdout
    except Exception:
        return None

    for line in out.splitlines():
        parts = line.split()
        # Expected format: "<ip> dev <iface> lladdr <mac> <state>"
        if len(parts) >= 5 and parts[0] == ip and parts[3] == "lladdr":
            return parts[4]
    return None


def scan_prefix(prefix: str) -> List[Dict[str, str]]:
    """
    Scan prefix.X for X in 1..254, return list of {ip, mac?}.

    Optimizations:
    - quick ping sweep to populate ARP;
    - restrict to IPs seen in ARP (likely online);
    - parallel Zengge queries with a thread pool.
    """
    # Nudge network so ARP has entries.
    _ping_sweep(prefix)
    time.sleep(0.5)

    candidates = _live_hosts_from_arp(prefix)
    if not candidates:
        # Fallback: no ARP data, scan entire /24.
        candidates = set(_all_hosts(prefix))

    found: List[Dict[str, str]] = []

    with ThreadPoolExecutor(max_workers=MAX_WORKERS) as executor:
        future_map = {executor.submit(send_query, ip): ip for ip in candidates}
        for fut in as_completed(future_map):
            ip = future_map[fut]
            try:
                ok = fut.result()
            except Exception:
                ok = False
            if ok:
                mac = arp_mac_for_ip(ip) or ""
                found.append({"ip": ip, "mac": mac})

    return found


def main() -> None:
    prefix = sys.argv[1] if len(sys.argv) >= 2 else DEFAULT_PREFIX
    if prefix.count(".") != 2:
        print(f"Expected prefix like '192.168.5', got '{prefix}'", file=sys.stderr)
        sys.exit(1)

    devices = scan_prefix(prefix)
    print(json.dumps(devices, indent=2))


if __name__ == "__main__":
    main()

