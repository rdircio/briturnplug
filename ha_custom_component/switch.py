"""Home Assistant switch entity for Briturn / Zengge 2014 plugs.

For plugs we only care about on/off. Like the light entity, it polls so HA
reflects changes made outside HA and self-heals dropped commands.
"""

from __future__ import annotations

import logging
from datetime import timedelta

from homeassistant.components.switch import SwitchEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DOMAIN, CONF_IP, CONF_NAME, CONF_MAC, ZENGGE_PORT
from .zengge import ZenggeLight

_LOGGER = logging.getLogger(__name__)

SCAN_INTERVAL = timedelta(seconds=30)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    data = hass.data[DOMAIN][entry.entry_id]
    device = ZenggeLight(data[CONF_IP], port=ZENGGE_PORT)
    entity = BriturnSwitch(entry.entry_id, data[CONF_NAME], device, data.get(CONF_MAC, ""))
    async_add_entities([entity], update_before_add=True)


class BriturnSwitch(SwitchEntity):
    """A Zengge plug exposed as an on/off switch."""

    def __init__(self, entry_id: str, name: str, device: ZenggeLight, mac: str) -> None:
        self._attr_unique_id = entry_id
        self._attr_name = name
        self._device = device
        self._is_on = False
        self._attr_available = True

        identifier = mac or device.host
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, identifier)},
            name=name,
            manufacturer="Briturn",
            model="Zengge Wi-Fi Plug",
        )

    @property
    def should_poll(self) -> bool:
        return True

    @property
    def is_on(self) -> bool:
        return self._is_on

    def update(self) -> None:
        """Poll the plug's real on/off state."""
        state = self._device.query()
        if state is None:
            self._attr_available = False
            return
        self._attr_available = True
        self._is_on = state.is_on

    async def async_turn_on(self, **kwargs) -> None:
        try:
            await self.hass.async_add_executor_job(self._device.set_power, True)
        except OSError as e:
            _LOGGER.warning("Failed to turn on %s (%s): %s", self._attr_name, self._device.host, e)
            return
        self._is_on = True
        self._attr_available = True
        self.async_write_ha_state()

    async def async_turn_off(self, **kwargs) -> None:
        try:
            await self.hass.async_add_executor_job(self._device.set_power, False)
        except OSError as e:
            _LOGGER.warning("Failed to turn off %s (%s): %s", self._attr_name, self._device.host, e)
            return
        self._is_on = False
        self._attr_available = True
        self.async_write_ha_state()
