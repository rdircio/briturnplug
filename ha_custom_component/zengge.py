"""
Zengge "2014" Wi-Fi light/plug protocol library.

This is the single source of truth for talking to Briturn / Zengge devices that
speak the 2014 protocol over TCP port 5577. Everything else in this project
(the Home Assistant light and switch entities, the config-flow scanner, and the
standalone dev tools) builds on this module so the wire format lives in exactly
one place.

Deliberately has NO Home Assistant dependency, so the standalone scripts can
import it too. Home-Assistant-specific mapping (our Mode <-> HA ColorMode) lives
in light.py, not here.

------------------------------------------------------------------------------
Protocol summary (reverse-engineered, see vikstrous/zengge-lightcontrol)
------------------------------------------------------------------------------
All frames are a fixed list of bytes followed by a 1-byte checksum = the sum of
all preceding bytes, masked to 8 bits.

  Query state : 81 8A 8B <csum>
                -> 14-byte reply (see parse_state for the byte layout)

  Power on/off: 71 <23=on | 24=off> <F0=from-app | 0F=from-remote> <csum>

  Set colour  : 31 R G B W1 W2 <mode> <csum>
                mode byte F0 = the device stores/reports this as RGB mode,
                          0F = the device stores/reports this as WHITE mode.
                R,G,B are the colour channels; W1,W2 are the two white
                (warm/cool) channels. Only one pair is non-zero at a time.

Important device behaviour this library is built around:

  * Power and colour are INDEPENDENT registers. A "set colour" (0x31) frame does
    not reliably turn the device on across all firmware revisions: some auto-on,
    some don't. So turning on ALWAYS sends an explicit power-on frame first, then
    the colour frame. (The two Briturn bulbs tested do auto-on, but we don't rely
    on it.)

  * Which of white/RGB the device ends up in is decided by the MODE we send, not
    by "whichever value happens to be set", so the reported colour mode and the
    device always agree.
"""

from __future__ import annotations

import enum
import logging
import math
import socket
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import List, Optional, Tuple

_LOGGER = logging.getLogger(__name__)

DEFAULT_PORT = 5577

# Kelvin range the Briturn bulbs support.
MIN_KELVIN = 2700  # warm
MAX_KELVIN = 6500  # cold

# Parabola coefficients mapping colour temperature (K) to the warm/cool white
# byte split. Derived empirically: 2700K-4000K-6500K maps to 00-80-FF.
_TEMP_A = -0.0000122348
_TEMP_B = 0.179666
_TEMP_C = -395.90526


class Mode(enum.Enum):
    """Colour mode the device is in. Library-local (no HA dependency)."""

    RGB = "rgb"
    WHITE = "white"


@dataclass
class LightState:
    """A decoded snapshot of a device's state."""

    is_on: bool
    mode: Mode
    brightness: int           # 0-255
    rgb: Tuple[int, int, int]  # full-brightness colour (0-255 each)
    kelvin: int               # colour temperature in white mode (else MIN_KELVIN)


# ---------------------------------------------------------------------------
# Low-level framing
# ---------------------------------------------------------------------------

def checksum(data: bytes) -> int:
    """8-bit sum of all bytes — the trailing byte of every frame."""
    return sum(data) & 0xFF


def _frame(payload: List[int]) -> bytes:
    """Wrap a payload as bytes + checksum."""
    body = bytes(payload)
    return body + bytes([checksum(body)])


def build_query() -> bytes:
    """Frame that asks the device for its 14-byte state reply."""
    return _frame([0x81, 0x8A, 0x8B])


def build_onoff(on: bool, from_app: bool = True) -> bytes:
    """Power on/off frame. `from_app` selects the F0/0F origin flag."""
    return _frame([0x71, 0x23 if on else 0x24, 0xF0 if from_app else 0x0F])


# ---------------------------------------------------------------------------
# Colour-temperature maths
# ---------------------------------------------------------------------------

def kelvin_to_white_bytes(kelvin: int) -> Tuple[int, int]:
    """Convert a colour temperature to the (warm, cool) white byte pair.

    The two bytes always sum to ~255, so scaling both by an intensity gives a
    dimmed white of the same temperature.
    """
    kelvin = max(MIN_KELVIN, min(MAX_KELVIN, kelvin))
    f = _TEMP_A * kelvin * kelvin + _TEMP_B * kelvin + _TEMP_C
    warm = int(round(256 - f))
    cool = int(round(f))
    return max(0, min(255, warm)), max(0, min(255, cool))


def white_bytes_to_kelvin(warm: int, cool: int) -> int:
    """Inverse of kelvin_to_white_bytes, using the warm/cool ratio.

    Ratio-based, so it is independent of the overall brightness. The forward map
    is cool_level = A*k^2 + B*k + C (0..255); here we normalise the cool channel
    back to that 0..255 level and solve the parabola for k.

    (The original integration solved A*k^2 + B*k + C = 0 instead of
    = cool_level, so it always returned ~2700K; this is the corrected inverse.)
    """
    total = warm + cool
    if total == 0:
        return MIN_KELVIN
    cool_level = 255.0 * cool / total  # the 0..255 value the forward map produced

    # Solve A*k^2 + B*k + (C - cool_level) = 0 for k, taking the in-range root.
    disc = _TEMP_B * _TEMP_B - 4 * _TEMP_A * (_TEMP_C - cool_level)
    if disc < 0:
        disc = 0.0
    root = math.sqrt(disc)
    for k in ((-_TEMP_B + root) / (2 * _TEMP_A), (-_TEMP_B - root) / (2 * _TEMP_A)):
        if MIN_KELVIN - 50 <= k <= MAX_KELVIN + 50:
            return max(MIN_KELVIN, min(MAX_KELVIN, int(round(k))))
    # Fallback: clamp whichever root is closest to the valid band.
    k = (-_TEMP_B + root) / (2 * _TEMP_A)
    return max(MIN_KELVIN, min(MAX_KELVIN, int(round(k))))


def _scale(channel: int, intensity: int) -> int:
    """Scale a 0-255 channel by a 0-255 intensity, rounded and clamped."""
    return max(0, min(255, int(round(channel * intensity / 255))))


def build_color(
    mode: Mode,
    brightness: Optional[int] = None,
    rgb: Optional[Tuple[int, int, int]] = None,
    kelvin: Optional[int] = None,
) -> bytes:
    """Build a 0x31 colour frame for the given MODE.

    The mode decides white vs RGB; the unused channels are zeroed. Brightness
    defaults to full, colour to white, temperature to warm.
    """
    intensity = 255 if brightness is None else max(0, min(255, int(brightness)))

    if mode is Mode.WHITE:
        warm, cool = kelvin_to_white_bytes(kelvin if kelvin is not None else MIN_KELVIN)
        payload = [0x31, 0x00, 0x00, 0x00, _scale(warm, intensity), _scale(cool, intensity), 0x0F]
    else:
        r, g, b = rgb if rgb is not None else (255, 255, 255)
        payload = [0x31, _scale(r, intensity), _scale(g, intensity), _scale(b, intensity), 0x00, 0x00, 0xF0]

    return _frame(payload)


def parse_state(reply: bytes) -> Optional[LightState]:
    """Decode a 14-byte query reply into a LightState, or None if malformed.

    Byte layout used:
        [2]  power    (0x23 on / 0x24 off)
        [6]  R   [7] G   [8] B
        [9]  warm white   [11] cool white
        [12] mode flag (0xF0 = RGB, else WHITE)
    """
    if reply is None or len(reply) < 13:
        return None

    is_on = reply[2] == 0x23
    mode = Mode.RGB if reply[12] == 0xF0 else Mode.WHITE

    if mode is Mode.RGB:
        # Brightness is the brightest channel; colour is renormalised to full.
        brightness = max(reply[6], reply[7], reply[8])
    else:
        # White brightness is the sum of the two white channels (~255 at full).
        brightness = min(255, reply[9] + reply[11])

    brightness = brightness if brightness != 0 else 255
    # Renormalise the stored (already intensity-scaled) channels back to a
    # full-brightness colour, matching Home Assistant's rgb_color convention.
    rgb = (
        max(0, min(255, int(round(0xFF * reply[6] / brightness)))),
        max(0, min(255, int(round(0xFF * reply[7] / brightness)))),
        max(0, min(255, int(round(0xFF * reply[8] / brightness)))),
    )
    kelvin = MIN_KELVIN if mode is Mode.RGB else white_bytes_to_kelvin(reply[9], reply[11])

    return LightState(is_on=is_on, mode=mode, brightness=brightness, rgb=rgb, kelvin=kelvin)


# ---------------------------------------------------------------------------
# Device wrapper
# ---------------------------------------------------------------------------

class ZenggeLight:
    """A single Zengge device at an IP, with connection handling and retries.

    All blocking socket I/O lives here. Callers in Home Assistant run these
    methods in an executor so the event loop is never blocked.
    """

    def __init__(self, host: str, port: int = DEFAULT_PORT,
                 timeout: float = 2.0, retries: int = 1) -> None:
        self.host = host
        self.port = port
        self.timeout = timeout
        self.retries = max(0, retries)

    # -- transport ---------------------------------------------------------

    def _send_frames(self, frames: List[bytes], read_reply: bool) -> Optional[bytes]:
        """Send one or more frames over a single connection; optionally read.

        Retries the whole exchange on connection error (transient Wi-Fi drops),
        up to `self.retries` extra attempts.
        """
        last_err: Optional[Exception] = None
        for attempt in range(self.retries + 1):
            try:
                with socket.create_connection((self.host, self.port), timeout=self.timeout) as s:
                    for i, frame in enumerate(frames):
                        s.sendall(frame)
                        if i < len(frames) - 1:
                            time.sleep(0.05)  # small gap so the device accepts both
                    if read_reply:
                        s.settimeout(min(self.timeout, 1.5))
                        try:
                            return s.recv(64)
                        except socket.timeout:
                            return None
                    return b""
            except OSError as e:
                last_err = e
                _LOGGER.debug("[%s] send attempt %d failed: %s", self.host, attempt + 1, e)
                time.sleep(0.1)
        if last_err:
            raise last_err
        return None

    # -- high-level operations --------------------------------------------

    def query(self) -> Optional[LightState]:
        """Read and decode the device's current state, or None if unreachable."""
        try:
            reply = self._send_frames([build_query()], read_reply=True)
        except OSError:
            return None
        return parse_state(reply)

    def set_power(self, on: bool) -> None:
        """Turn the device on or off with no colour change (used by plugs)."""
        self._send_frames([build_onoff(on)], read_reply=True)

    def set_light(
        self,
        on: bool,
        mode: Optional[Mode] = None,
        brightness: Optional[int] = None,
        rgb: Optional[Tuple[int, int, int]] = None,
        kelvin: Optional[int] = None,
    ) -> None:
        """Apply a full light state.

        Turn-on ALWAYS sends power-on first, then the colour frame, so off->on is
        reliable regardless of firmware. Turn-off sends only the power frame.
        """
        if not on:
            self._send_frames([build_onoff(False)], read_reply=True)
            return

        colour = build_color(mode or Mode.RGB, brightness, rgb, kelvin)
        self._send_frames([build_onoff(True), colour], read_reply=True)

    def is_alive(self) -> bool:
        """True if the device answers a state query — used for discovery."""
        return self.query() is not None


# ---------------------------------------------------------------------------
# LAN discovery
# ---------------------------------------------------------------------------
#
# Tuned for the cheap Zengge Wi-Fi chips: a flat, all-at-once connect burst is
# sub-second but UNRELIABLE — the chips drop connections under a SYN flood and
# get missed — so we use moderate concurrency plus a few per-host retries. This
# finds every device on a /24 in a handful of seconds, a typical range in ~2-3 s.
# These defaults are referenced by the README and by the config-flow scanner.
SCAN_WORKERS = 40     # concurrent probes
SCAN_TIMEOUT = 0.35   # per-connection timeout (s) while scanning
SCAN_ATTEMPTS = 3     # probes per host before giving up


def _expand_spec(spec: str) -> List[str]:
    """Expand a scan spec into the list of IPs to probe.

    Accepts either form, matching config_flow's `_valid_spec`:
        'a.b.c'            -> a.b.c.1 .. a.b.c.254   (whole /24)
        'a.b.c.first-last' -> a.b.c.first .. a.b.c.last
    Raises ValueError on anything else (callers surface it as a scan error).
    """
    spec = spec.strip()
    parts = spec.split(".")
    if len(parts) == 4 and "-" in parts[3]:
        base = ".".join(parts[:3])
        lo, hi = parts[3].split("-", 1)
        first, last = int(lo), int(hi)
    elif len(parts) == 3:
        base = spec
        first, last = 1, 254
    else:
        raise ValueError(f"Invalid scan spec {spec!r}; use 'a.b.c' or 'a.b.c.first-last'")

    octets = [int(o) for o in base.split(".")]  # raises ValueError if non-numeric
    if len(octets) != 3 or not all(0 <= o <= 255 for o in octets):
        raise ValueError(f"Invalid network {base!r}")
    if not 0 <= first <= last <= 255:
        raise ValueError(f"Invalid host range in {spec!r}")

    return [f"{base}.{i}" for i in range(first, last + 1)]


def _probe(ip: str) -> bool:
    """One host: True if it answers a state query within the scan budget."""
    return ZenggeLight(ip, timeout=SCAN_TIMEOUT, retries=SCAN_ATTEMPTS - 1).is_alive()


def discover(spec: str) -> List[str]:
    """Scan `spec` and return the sorted IPs of every responding Zengge device.

    Blocking (runs in an executor from Home Assistant). See the SCAN_* note above
    for why this probes with concurrency + retries rather than a single burst.
    """
    ips = _expand_spec(spec)
    found: List[str] = []
    with ThreadPoolExecutor(max_workers=min(SCAN_WORKERS, len(ips) or 1)) as pool:
        for ip, alive in zip(ips, pool.map(_probe, ips)):
            if alive:
                found.append(ip)
    return sorted(found, key=lambda s: tuple(int(o) for o in s.split(".")))
