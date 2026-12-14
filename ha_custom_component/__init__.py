"""Briturn / Zengge integration setup.

Each config entry describes one device and carries a CONF_TYPE of "light" or
"switch", which selects the platform to forward the entry to.
"""

from __future__ import annotations

import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryError
from homeassistant.helpers.typing import ConfigType

from .const import DOMAIN, CONF_TYPE, CONF_TYPE_OPTIONS

_LOGGER = logging.getLogger(__name__)


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    return True


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    device_type = entry.data.get(CONF_TYPE)
    if device_type not in CONF_TYPE_OPTIONS:
        # Guard against an old or corrupt entry that has no/invalid type, which
        # would otherwise crash async_forward_entry_setups with None.
        raise ConfigEntryError(f"Unknown device type {device_type!r} for entry {entry.title}")

    _LOGGER.debug("Setting up %s as %s", entry.title, device_type)
    hass.data.setdefault(DOMAIN, {})
    hass.data[DOMAIN][entry.entry_id] = entry.data
    await hass.config_entries.async_forward_entry_setups(entry, [device_type])
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    device_type = entry.data.get(CONF_TYPE)
    if device_type not in CONF_TYPE_OPTIONS:
        return True
    unload_ok = await hass.config_entries.async_unload_platforms(entry, [device_type])
    if unload_ok:
        hass.data[DOMAIN].pop(entry.entry_id, None)
    return unload_ok
