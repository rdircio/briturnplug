#!/usr/bin/env python3
"""Tiny HTTP bridge: POST /briturn/<Name>/(on|off) -> Zengge command.

Resolves each configured plug's current IP from its MAC (via ARP, with a ping
sweep fallback) and sends on/off using the shared protocol library.
"""

import os
import subprocess
import sys
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import Dict, List, Optional
from urllib.parse import unquote

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "ha_custom_component"))
import zengge  # noqa: E402

# Configure plugs here. Prefer MAC so DHCP IP changes are handled; an explicit
# "ip" may be added to skip resolution.
#   {"name": "Living Room", "mac": "08:65:F0:0F:C9:FF"}
PLUGS: List[Dict[str, str]] = []

LAN_PREFIX = "192.168.68"  # for the ping-sweep fallback


def _norm(mac: str) -> str:
    return mac.strip().lower()


def _find_plug(name: str) -> Optional[Dict[str, str]]:
    name_l = name.strip().lower()
    return next((p for p in PLUGS if p.get("name", "").strip().lower() == name_l), None)


def _arp_lookup(mac: str) -> Optional[str]:
    mac = _norm(mac)
    try:
        out = subprocess.run(["ip", "neigh", "show"], capture_output=True, text=True, check=False).stdout
    except Exception:
        return None
    for line in out.splitlines():
        parts = line.split()
        if len(parts) >= 5 and _norm(parts[4]) == mac:
            return parts[0]
    return None


def _ping_sweep(prefix: str) -> None:
    cmd = f"for i in $(seq 1 254); do ping -c1 -W1 {prefix}.$i >/dev/null 2>&1 & done; wait"
    subprocess.run(["bash", "-lc", cmd], check=False)


def _resolve_ip(plug: Dict[str, str]) -> Optional[str]:
    if plug.get("ip"):
        return plug["ip"]
    mac = plug.get("mac")
    if not mac:
        return None
    ip = _arp_lookup(mac)
    if ip:
        return ip
    _ping_sweep(LAN_PREFIX)
    time.sleep(1)
    return _arp_lookup(mac)


class BriturnHandler(BaseHTTPRequestHandler):
    def do_POST(self) -> None:
        parts = self.path.strip("/").split("/")
        if len(parts) != 3 or parts[0] != "briturn":
            self.send_error(404, "Invalid path"); return
        _, raw_name, action = parts
        if action not in ("on", "off"):
            self.send_error(400, "Action must be 'on' or 'off'"); return

        plug = _find_plug(unquote(raw_name))
        if not plug:
            self.send_error(404, f"Unknown plug: {unquote(raw_name)}"); return
        ip = _resolve_ip(plug)
        if not ip:
            self.send_error(504, "Could not resolve plug IP"); return

        try:
            zengge.ZenggeLight(ip).set_power(action == "on")
        except OSError as e:
            self.send_error(502, f"Socket error talking to {ip}: {e}"); return

        self.send_response(204)
        self.end_headers()

    def log_message(self, fmt: str, *args) -> None:
        return  # quiet


def main() -> None:
    server = HTTPServer(("0.0.0.0", 8081), BriturnHandler)
    print("briturn-bridge on http://0.0.0.0:8081/briturn/<Name>/(on|off)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
