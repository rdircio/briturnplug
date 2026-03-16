#!/usr/bin/env python3
import socket
import subprocess
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import Optional, Dict, List
from urllib.parse import unquote

from briturn_test import _zengge_set_power, send_cmd  # reuse your tested logic


# Configure your plugs here.
# Prefer MACs so the bridge can find the current IP even if DHCP changes it.
# Example entry:
#   {"name": "Living Room", "mac": "08:65:F0:0F:C9:FF"}
PLUGS: List[Dict[str, str]] = [
    # TODO: fill in real MAC addresses:
    # {"name": "Plug 81", "mac": "AA:BB:CC:DD:EE:FF"},
    # {"name": "Plug 82", "mac": "11:22:33:44:55:66"},
]

# Fallback: if you prefer, you can optionally set a fixed IP in an entry:
#   {"name": "Plug 81", "mac": "AA:BB:CC:DD:EE:FF", "ip": "192.168.5.81"}

# Your LAN CIDR for a quick sweep when ARP has no entry.
LAN_PREFIX = "192.168.5"


def _normalize_mac(mac: str) -> str:
    return mac.strip().lower()


def _find_plug_by_name(name: str) -> Optional[Dict[str, str]]:
    name_l = name.strip().lower()
    for plug in PLUGS:
        if plug.get("name", "").strip().lower() == name_l:
            return plug
    return None


def _arp_lookup(mac: str) -> Optional[str]:
    mac = _normalize_mac(mac)
    try:
        out = subprocess.run(
            ["ip", "neigh", "show"],
            capture_output=True,
            text=True,
            check=False,
        ).stdout
    except Exception:
        return None

    for line in out.splitlines():
        parts = line.split()
        if len(parts) >= 5:
            ip, _, _, mac_addr = parts[:4]
            if _normalize_mac(mac_addr) == mac:
                return ip
    return None


def _ping_sweep(prefix: str) -> None:
    # Lightweight parallel sweep across /24; errors ignored.
    cmd = f"for i in $(seq 1 254); do ping -c1 -W1 {prefix}.$i >/dev/null 2>&1 & done; wait"
    subprocess.run(["bash", "-lc", cmd], check=False)


def _resolve_ip_for_plug(plug: Dict[str, str]) -> Optional[str]:
    # If an explicit IP is configured, use it directly.
    if "ip" in plug and plug["ip"]:
        return plug["ip"]

    mac = plug.get("mac")
    if not mac:
        return None

    ip = _arp_lookup(mac)
    if ip:
        return ip

    # ARP miss – nudge the network, then try again.
    _ping_sweep(LAN_PREFIX)
    time.sleep(1)
    return _arp_lookup(mac)


class BriturnHandler(BaseHTTPRequestHandler):
    def do_POST(self) -> None:
        # Expected paths: /briturn/<name>/on or /briturn/<name>/off
        parts = self.path.strip("/").split("/")
        if len(parts) != 3 or parts[0] != "briturn":
            self.send_error(404, "Invalid path")
            return

        _, raw_name, action = parts
        name = unquote(raw_name)

        if action not in ("on", "off"):
            self.send_error(400, "Action must be 'on' or 'off'")
            return

        plug = _find_plug_by_name(name)
        if not plug:
            self.send_error(404, f"Unknown plug name: {name}")
            return

        ip = _resolve_ip_for_plug(plug)
        if not ip:
            self.send_error(504, f"Could not resolve IP for plug '{name}'")
            return

        try:
            cmd = _zengge_set_power(on=(action == "on"))
            # Reuse your existing helper for logging/behavior.
            send_cmd(ip, cmd, label=f"{action.upper()} via bridge")
        except (socket.error, OSError) as e:
            self.send_error(502, f"Socket error talking to {ip}: {e}")
            return
        except Exception as e:
            self.send_error(502, f"Error sending command: {e}")
            return

        self.send_response(204)
        self.end_headers()

    def log_message(self, fmt: str, *args) -> None:
        # Quiet default HTTP server logging; uncomment for debugging.
        # print(f"[briturn-bridge] {self.address_string()} - " + fmt % args)
        return


def main() -> None:
    server = HTTPServer(("0.0.0.0", 8081), BriturnHandler)
    print("briturn-bridge listening on http://0.0.0.0:8081/briturn/<Name>/(on|off)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()

