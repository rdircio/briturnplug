from __future__ import annotations

import logging
import socket
import time
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.typing import ConfigType

from .const import DOMAIN, ZENGGE_PORT

_LOGGER = logging.getLogger(__name__)


def _checksum(data: bytes) -> int:
    return sum(data) & 0xFF


def build_query_cmd() -> bytes:
    cmd = bytes([0x81, 0x8A, 0x8B])
    return cmd + bytes([_checksum(cmd)])


def build_power_cmd(on: bool, remote: bool = True) -> bytes:
    cmd = bytes([0x71, 0x23 if on else 0x24, 0xF0 if remote else 0x0F])
    return cmd + bytes([_checksum(cmd)])


def send_power(ip: str, on: bool) -> None:
    cmd = build_power_cmd(on)
    # Slightly longer timeout so rapid toggles or brief Wi-Fi hiccups
    # don't immediately surface as failures.
    with socket.create_connection((ip, ZENGGE_PORT), timeout=2.0) as s:
        s.sendall(cmd)
        time.sleep(0.1)


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    return True


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    hass.data.setdefault(DOMAIN, {})
    hass.data[DOMAIN][entry.entry_id] = entry.data
    await hass.config_entries.async_forward_entry_setups(entry, ["switch"])
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    unload_ok = await hass.config_entries.async_unload_platforms(entry, ["switch"])
    if unload_ok:
        hass.data[DOMAIN].pop(entry.entry_id, None)
    return unload_ok

