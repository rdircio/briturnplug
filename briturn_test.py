#!/usr/bin/env python3
"""Low-level CLI test tool for Zengge 2014 devices.

All protocol logic comes from the shared library (ha_custom_component/zengge.py)
so this tool and the Home Assistant integration always speak the same wire
format.

Usage:
  python3 briturn_test.py <ip> on
  python3 briturn_test.py <ip> off
  python3 briturn_test.py <ip> query
  python3 briturn_test.py <ip> rgb <RR> <GG> <BB> [II]    # hex channels, optional intensity
  python3 briturn_test.py <ip> white <kelvin> [II]        # e.g. white 4000 ff
  python3 briturn_test.py <ip> raw <hex ...>              # send exact bytes
  python3 briturn_test.py <ip> rawc <hex ...>             # append checksum
"""

import os
import socket
import sys
import time

# Make the shared library importable from the component folder.
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "ha_custom_component"))
import zengge  # noqa: E402  (shared protocol library)


def send_frame(ip: str, frame: bytes, label: str = "") -> None:
    """Send one frame and print any reply, decoding it if it's a state frame."""
    print(f"[{ip}] send {label or ''} {frame.hex(' ')}")
    try:
        with socket.create_connection((ip, zengge.DEFAULT_PORT), timeout=3) as s:
            s.sendall(frame)
            time.sleep(0.2)
            s.settimeout(1.0)
            try:
                resp = s.recv(64)
                print(f"[{ip}] reply ({len(resp)} bytes): {resp.hex(' ')}")
                state = zengge.parse_state(resp)
                if state:
                    print(f"[{ip}] state: {state}")
            except socket.timeout:
                print(f"[{ip}] no reply")
    except OSError as e:
        print(f"[{ip}] error: {e}")


def main() -> None:
    if len(sys.argv) < 3:
        print(__doc__)
        sys.exit(1)

    ip = sys.argv[1]
    action = sys.argv[2].lower()

    if action == "on":
        send_frame(ip, zengge.build_onoff(True), "ON")
    elif action == "off":
        send_frame(ip, zengge.build_onoff(False), "OFF")
    elif action == "query":
        send_frame(ip, zengge.build_query(), "QUERY")
    elif action == "rgb":
        if len(sys.argv) not in (6, 7):
            print("rgb needs: <RR> <GG> <BB> [II]"); sys.exit(1)
        r, g, b = (int(x, 16) for x in sys.argv[3:6])
        inten = int(sys.argv[6], 16) if len(sys.argv) == 7 else 255
        send_frame(ip, zengge.build_color(zengge.Mode.RGB, inten, (r, g, b)), f"RGB {r},{g},{b}@{inten}")
    elif action == "white":
        if len(sys.argv) not in (4, 5):
            print("white needs: <kelvin> [II]"); sys.exit(1)
        kelvin = int(sys.argv[3])
        inten = int(sys.argv[4], 16) if len(sys.argv) == 5 else 255
        send_frame(ip, zengge.build_color(zengge.Mode.WHITE, inten, kelvin=kelvin), f"WHITE {kelvin}K@{inten}")
    elif action == "raw":
        send_frame(ip, bytes.fromhex(" ".join(sys.argv[3:])), "RAW")
    elif action == "rawc":
        body = bytes.fromhex(" ".join(sys.argv[3:]))
        send_frame(ip, body + bytes([zengge.checksum(body)]), "RAWC")
    else:
        print(f"Unknown action {action!r}"); sys.exit(1)


if __name__ == "__main__":
    main()
