#!/usr/bin/env python3
"""Discover Zengge 2014 devices on the LAN and print them as JSON.

Uses the shared library's tuned scanner (moderate concurrency + per-host
retries — fast and reliable despite the bulbs' flakiness under load), then
resolves each responder's MAC from the ARP table.

Usage:
  python3 briturn_discover.py                     # whole /24, DEFAULT_PREFIX
  python3 briturn_discover.py 192.168.68          # whole /24
  python3 briturn_discover.py 192.168.68.100-135  # just that range (fastest)
"""

import json
import os
import subprocess
import sys
from typing import Dict, List, Optional

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "ha_custom_component"))
import zengge  # noqa: E402

DEFAULT_PREFIX = "192.168.68"


def _arp_mac(ip: str) -> Optional[str]:
    """Best-effort MAC lookup for an IP from the kernel ARP table (Linux)."""
    try:
        out = subprocess.run(["ip", "neigh", "show", ip], capture_output=True, text=True, check=False).stdout
    except Exception:
        return None
    for line in out.splitlines():
        parts = line.split()
        if len(parts) >= 5 and parts[0] == ip and parts[3] == "lladdr":
            return parts[4]
    return None


def scan(spec: str) -> List[Dict[str, str]]:
    """Return [{ip, mac}] for every Zengge device found in `spec`."""
    return [{"ip": ip, "mac": _arp_mac(ip) or ""} for ip in zengge.discover(spec)]


def main() -> None:
    spec = sys.argv[1] if len(sys.argv) >= 2 else DEFAULT_PREFIX
    try:
        print(json.dumps(scan(spec), indent=2))
    except ValueError as e:
        print(e, file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
