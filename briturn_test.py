import socket
import sys
import time

# Zengge "2014" protocol (vikstrous/zengge-lightcontrol): fixed-length, last byte = sum of preceding bytes
# SetPower: 0x71 = CommandSetPower, 0x23 = On, 0x24 = Off; then remote flag (0xf0 or 0x0f), then checksum
def _checksum(data: bytes) -> int:
    return sum(data) & 0xFF


def _zengge_set_power(on: bool, remote: bool = True) -> bytes:
    cmd = bytes([0x71, 0x23 if on else 0x24, 0xF0 if remote else 0x0F])
    return cmd + bytes([_checksum(cmd)])


def _zengge_get_state() -> bytes:
    cmd = bytes([0x81, 0x8A, 0x8B])
    return cmd + bytes([_checksum(cmd)])


def send_cmd(ip: str, cmd: bytes, label: str = "", expect_len: int = 0) -> None:
    print(f"\n[{ip}] Sending {label or cmd.hex(' ')}")
    try:
        with socket.create_connection((ip, 5577), timeout=3) as s:
            s.sendall(cmd)
            time.sleep(0.2)
            s.settimeout(1.0)
            try:
                resp = s.recv(64)
                print(f"[{ip}] Response ({len(resp)} bytes): {resp.hex(' ')}")
                if expect_len and len(resp) >= 6:
                    # Parse Zengge state: data[2] == 0x23 is on, 0x24 is off
                    is_on = resp[2] == 0x23
                    print(f"[{ip}] Parsed state: power={'ON' if is_on else 'OFF'}")
            except socket.timeout:
                print(f"[{ip}] No response (timeout)")
    except Exception as e:
        print(f"[{ip}] Error: {e}")


def main() -> None:
    if len(sys.argv) < 3:
        print("Usage: python3 briturn_test.py <ip> <on|off|query|raw> [hex-bytes]")
        print("  on/off  = Zengge 2014 protocol (0x71 + 0x23/0x24 + 0xf0 + checksum)")
        print("  query   = request state (0x81 0x8a 0x8b + checksum), 14-byte response")
        print("  raw     = send custom hex (e.g. raw 71 23 f0 70)")
        print("Examples:")
        print("  python3 briturn_test.py 192.168.5.81 on")
        print("  python3 briturn_test.py 192.168.5.82 off")
        print("  python3 briturn_test.py 192.168.5.81 query")
        sys.exit(1)

    ip = sys.argv[1]
    action = sys.argv[2].lower()

    if action == "on":
        send_cmd(ip, _zengge_set_power(True), label="ON (Zengge 71 23 f0 + csum)")
    elif action == "off":
        send_cmd(ip, _zengge_set_power(False), label="OFF (Zengge 71 24 f0 + csum)")
    elif action == "query":
        send_cmd(ip, _zengge_get_state(), label="QUERY state (81 8a 8b + csum)", expect_len=14)
    elif action == "raw":
        if len(sys.argv) < 4:
            print("For 'raw', provide hex bytes, e.g.: cc 23 33")
            sys.exit(1)
        hex_str = " ".join(sys.argv[3:])
        try:
            cmd = bytes.fromhex(hex_str)
        except ValueError as e:
            print(f"Invalid hex: {e}")
            sys.exit(1)
        send_cmd(ip, cmd, label=f"RAW {hex_str}")
    else:
        print(f"Unknown action '{action}'. Use on|off|query|raw.")
        sys.exit(1)


if __name__ == "__main__":
    main()

