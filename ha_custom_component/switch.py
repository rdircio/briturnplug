from __future__ import annotations

import logging
import socket

from homeassistant.components.switch import SwitchEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.device_registry import DeviceInfo

from .const import DOMAIN, CONF_IP, CONF_NAME, CONF_MAC
from . import send_power

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    data = hass.data[DOMAIN][entry.entry_id]
    ip = data[CONF_IP]
    name = data[CONF_NAME]
    mac = data.get(CONF_MAC, "")
    async_add_entities([BriturnSwitch(entry.entry_id, name, ip, mac)])


class BriturnSwitch(SwitchEntity):
    def __init__(self, entry_id: str, name: str, ip: str, mac: str) -> None:
        self._attr_unique_id = entry_id
        self._attr_name = name
        self._ip = ip
        self._is_on = False
        # Expose as a proper Device so HA shows "Device Info" and allows
        # device-based automations.
        identifier = mac or ip
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, identifier)},
            name=name,
            manufacturer="Briturn",
            model="Zengge Wi-Fi Plug",
        )

    @property
    def is_on(self) -> bool:
        return self._is_on

    async def async_turn_on(self, **kwargs) -> None:
        try:
            await self.hass.async_add_executor_job(send_power, self._ip, True)
            self._is_on = True
            self.async_write_ha_state()
        except (OSError, socket.error) as e:
            _LOGGER.warning("Failed to turn on %s (%s): %s", self._attr_name, self._ip, e)

    async def async_turn_off(self, **kwargs) -> None:
        try:
            await self.hass.async_add_executor_job(send_power, self._ip, False)
            self._is_on = False
            self.async_write_ha_state()
        except (OSError, socket.error) as e:
            _LOGGER.warning("Failed to turn off %s (%s): %s", self._attr_name, self._ip, e)

