"""Unit tests for the Zengge 2014 protocol library (ha_custom_component/zengge.py).

Pure protocol + maths + discovery logic — no Home Assistant and no real network,
so they run anywhere with just the stdlib:

    python3 -m unittest discover -s tests        # from the repo root
    # or, if you have pytest:
    python3 -m pytest tests

Socket I/O is exercised with a fake connection (unittest.mock), so these never
touch a real device.
"""

import os
import sys
import unittest
from unittest import mock

# Import the shared library straight from the component folder, the same way the
# standalone CLI tools do — no packaging/install needed.
sys.path.insert(
    0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "ha_custom_component")
)
import zengge  # noqa: E402


class FakeSocket:
    """Minimal stand-in for a socket returned by socket.create_connection().

    Records every frame passed to sendall() and hands back a canned recv()
    payload, so we can assert exactly what the library put on the wire.
    """

    def __init__(self, reply: bytes = b""):
        self.reply = reply
        self.sent = []

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def sendall(self, data):
        self.sent.append(bytes(data))

    def settimeout(self, _):
        pass

    def recv(self, _n):
        return self.reply


def _valid_reply(power=0x23, r=0xFF, g=0x00, b=0x00, warm=0x00, cool=0x00, mode=0xF0):
    """Build a 14-byte state reply with the bytes parse_state() reads."""
    buf = bytearray(14)
    buf[2] = power
    buf[6], buf[7], buf[8] = r, g, b
    buf[9], buf[11] = warm, cool
    buf[12] = mode
    return bytes(buf)


# ---------------------------------------------------------------------------
# Framing / checksum
# ---------------------------------------------------------------------------

class TestFraming(unittest.TestCase):
    def test_checksum_is_low_byte_of_sum(self):
        self.assertEqual(zengge.checksum(b"\x81\x8a\x8b"), (0x81 + 0x8A + 0x8B) & 0xFF)
        self.assertEqual(zengge.checksum(bytes([0xFF, 0xFF])), 0xFE)  # wraps at 8 bits

    def test_query_frame_exact_bytes(self):
        self.assertEqual(zengge.build_query(), bytes([0x81, 0x8A, 0x8B, 0x96]))

    def test_onoff_frames(self):
        on = zengge.build_onoff(True)
        off = zengge.build_onoff(False)
        self.assertEqual(on[:3], bytes([0x71, 0x23, 0xF0]))
        self.assertEqual(off[:3], bytes([0x71, 0x24, 0xF0]))
        # from_remote flips the origin flag.
        self.assertEqual(zengge.build_onoff(True, from_app=False)[2], 0x0F)

    def test_every_frame_ends_with_its_checksum(self):
        for frame in (zengge.build_query(), zengge.build_onoff(True), zengge.build_onoff(False)):
            self.assertEqual(frame[-1], zengge.checksum(frame[:-1]))


# ---------------------------------------------------------------------------
# Colour-temperature maths (guards the corrected inverse)
# ---------------------------------------------------------------------------

class TestColourTemp(unittest.TestCase):
    def test_kelvin_clamped_to_supported_band(self):
        self.assertEqual(
            zengge.kelvin_to_white_bytes(1000), zengge.kelvin_to_white_bytes(zengge.MIN_KELVIN)
        )
        self.assertEqual(
            zengge.kelvin_to_white_bytes(9000), zengge.kelvin_to_white_bytes(zengge.MAX_KELVIN)
        )

    def test_white_bytes_sum_near_255(self):
        for k in (2700, 4000, 5000, 6500):
            warm, cool = zengge.kelvin_to_white_bytes(k)
            self.assertAlmostEqual(warm + cool, 255, delta=2)

    def test_kelvin_roundtrip_is_accurate(self):
        # The old code always returned ~2700K; the inverse must now track input.
        for k in (2700, 3200, 4000, 5000, 6500):
            warm, cool = zengge.kelvin_to_white_bytes(k)
            back = zengge.white_bytes_to_kelvin(warm, cool)
            self.assertAlmostEqual(back, k, delta=120, msg=f"{k}K -> {back}K")

    def test_roundtrip_is_brightness_independent(self):
        warm, cool = zengge.kelvin_to_white_bytes(4000)
        # Halve both channels (a dimmer white of the same temperature).
        self.assertAlmostEqual(
            zengge.white_bytes_to_kelvin(warm // 2, cool // 2),
            zengge.white_bytes_to_kelvin(warm, cool),
            delta=120,
        )

    def test_zero_white_defaults_to_min_kelvin(self):
        self.assertEqual(zengge.white_bytes_to_kelvin(0, 0), zengge.MIN_KELVIN)


# ---------------------------------------------------------------------------
# Colour frame building
# ---------------------------------------------------------------------------

class TestBuildColor(unittest.TestCase):
    def test_rgb_frame_layout_and_mode_byte(self):
        frame = zengge.build_color(zengge.Mode.RGB, brightness=255, rgb=(255, 0, 0))
        self.assertEqual(frame[0], 0x31)
        self.assertEqual((frame[1], frame[2], frame[3]), (255, 0, 0))  # R,G,B
        self.assertEqual((frame[4], frame[5]), (0, 0))                 # white channels zeroed
        self.assertEqual(frame[6], 0xF0)                               # RGB mode flag
        self.assertEqual(frame[-1], zengge.checksum(frame[:-1]))

    def test_white_frame_layout_and_mode_byte(self):
        frame = zengge.build_color(zengge.Mode.WHITE, brightness=255, kelvin=4000)
        self.assertEqual(frame[0], 0x31)
        self.assertEqual((frame[1], frame[2], frame[3]), (0, 0, 0))    # RGB zeroed
        self.assertGreater(frame[4] + frame[5], 0)                     # some white output
        self.assertEqual(frame[6], 0x0F)                               # WHITE mode flag

    def test_brightness_scales_channels(self):
        full = zengge.build_color(zengge.Mode.RGB, brightness=255, rgb=(200, 100, 50))
        half = zengge.build_color(zengge.Mode.RGB, brightness=128, rgb=(200, 100, 50))
        self.assertLess(half[1], full[1])
        self.assertAlmostEqual(half[1], round(200 * 128 / 255), delta=1)


# ---------------------------------------------------------------------------
# State parsing
# ---------------------------------------------------------------------------

class TestParseState(unittest.TestCase):
    def test_too_short_reply_is_none(self):
        self.assertIsNone(zengge.parse_state(b"\x00\x00"))
        self.assertIsNone(zengge.parse_state(None))

    def test_power_and_mode_decoded(self):
        on_rgb = zengge.parse_state(_valid_reply(power=0x23, mode=0xF0))
        self.assertTrue(on_rgb.is_on)
        self.assertIs(on_rgb.mode, zengge.Mode.RGB)
        off_white = zengge.parse_state(_valid_reply(power=0x24, mode=0x0F))
        self.assertFalse(off_white.is_on)
        self.assertIs(off_white.mode, zengge.Mode.WHITE)

    def test_rgb_renormalised_to_full_brightness(self):
        # Half-bright red should report brightness ~128 and full-saturation colour.
        state = zengge.parse_state(_valid_reply(r=128, g=0, b=0, mode=0xF0))
        self.assertAlmostEqual(state.brightness, 128, delta=1)
        self.assertEqual(state.rgb, (255, 0, 0))

    def test_white_brightness_is_channel_sum(self):
        state = zengge.parse_state(_valid_reply(warm=100, cool=100, mode=0x0F))
        self.assertAlmostEqual(state.brightness, 200, delta=1)


# ---------------------------------------------------------------------------
# Discovery spec expansion (guards the restored scanner)
# ---------------------------------------------------------------------------

class TestExpandSpec(unittest.TestCase):
    def test_whole_24(self):
        self.assertEqual(zengge._expand_spec("192.168.68"),
                         [f"192.168.68.{i}" for i in range(1, 255)])

    def test_range(self):
        self.assertEqual(zengge._expand_spec("192.168.68.100-110"),
                         [f"192.168.68.{i}" for i in range(100, 111)])

    def test_single_host_range(self):
        self.assertEqual(zengge._expand_spec("10.0.0.5-5"), ["10.0.0.5"])

    def test_bad_specs_raise(self):
        for bad in ("", "192.168", "192.168.68.100.5", "abc.def.ghi",
                    "192.168.68.200-100", "192.168.68.0-999"):
            with self.assertRaises(ValueError, msg=f"accepted {bad!r}"):
                zengge._expand_spec(bad)


# ---------------------------------------------------------------------------
# ZenggeLight wire behaviour (fake socket)
# ---------------------------------------------------------------------------

class TestZenggeLight(unittest.TestCase):
    def _patch_socket(self, reply=b""):
        fake = FakeSocket(reply)
        patcher = mock.patch.object(zengge.socket, "create_connection", return_value=fake)
        self.addCleanup(patcher.stop)
        patcher.start()
        # Don't actually sleep between frames.
        sleep_patch = mock.patch.object(zengge.time, "sleep", lambda *_: None)
        self.addCleanup(sleep_patch.stop)
        sleep_patch.start()
        return fake

    def test_query_decodes_reply(self):
        self._patch_socket(_valid_reply(power=0x23, r=0xFF, mode=0xF0))
        state = zengge.ZenggeLight("1.2.3.4").query()
        self.assertIsNotNone(state)
        self.assertTrue(state.is_on)
        self.assertEqual(state.rgb, (255, 0, 0))

    def test_turn_on_sends_power_then_colour(self):
        # The reliability fix: power-on must precede the colour frame.
        fake = self._patch_socket(_valid_reply())
        zengge.ZenggeLight("1.2.3.4").set_light(True, zengge.Mode.RGB, 255, (255, 0, 0))
        self.assertEqual(len(fake.sent), 2)
        self.assertEqual(fake.sent[0][:2], bytes([0x71, 0x23]))  # power ON first
        self.assertEqual(fake.sent[1][0], 0x31)                  # colour second

    def test_turn_off_sends_only_power_off(self):
        fake = self._patch_socket(_valid_reply())
        zengge.ZenggeLight("1.2.3.4").set_light(False)
        self.assertEqual(len(fake.sent), 1)
        self.assertEqual(fake.sent[0][:2], bytes([0x71, 0x24]))

    def test_set_power_sends_single_onoff_frame(self):
        fake = self._patch_socket(_valid_reply())
        zengge.ZenggeLight("1.2.3.4").set_power(True)
        self.assertEqual(len(fake.sent), 1)
        self.assertEqual(fake.sent[0][:2], bytes([0x71, 0x23]))

    def test_query_returns_none_when_unreachable(self):
        patcher = mock.patch.object(
            zengge.socket, "create_connection", side_effect=OSError("no route")
        )
        self.addCleanup(patcher.stop)
        patcher.start()
        dev = zengge.ZenggeLight("1.2.3.4", retries=0)
        self.assertIsNone(dev.query())
        self.assertFalse(dev.is_alive())


if __name__ == "__main__":
    unittest.main(verbosity=2)
