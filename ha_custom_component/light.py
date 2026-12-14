"""Home Assistant light entity for Briturn / Zengge 2014 bulbs.

Thin HA wrapper around the protocol library in zengge.py. Its only real jobs are
to map between the library's Mode and HA's ColorMode, keep the entity's reported
state in sync with the bulb (via polling), and run the blocking socket calls in
an executor.
"""

from __future__ import annotations

import logging

from homeassistant.components.light import ColorMode, LightEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from datetime import timedelta

from .const import DOMAIN, CONF_IP, CONF_NAME, CONF_MAC, ZENGGE_PORT
from .zengge import ZenggeLight, Mode, MIN_KELVIN, MAX_KELVIN

_LOGGER = logging.getLogger(__name__)

# Re-read each bulb this often so HA notices changes made from the vendor app, a
# remote, or a power cut, and self-heals if a command was ever dropped.
SCAN_INTERVAL = timedelta(seconds=30)

# Mapping between the library's colour mode and Home Assistant's.
_HA_FROM_MODE = {Mode.RGB: ColorMode.RGB, Mode.WHITE: ColorMode.COLOR_TEMP}
_MODE_FROM_HA = {v: k for k, v in _HA_FROM_MODE.items()}


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    data = hass.data[DOMAIN][entry.entry_id]
    device = ZenggeLight(data[CONF_IP], port=ZENGGE_PORT)
    entity = BriturnLight(entry.entry_id, data[CONF_NAME], device, data.get(CONF_MAC, ""))
    # update_before_add performs the first read off the event loop.
    async_add_entities([entity], update_before_add=True)


class BriturnLight(LightEntity):
    """An RGB + tunable-white Zengge bulb."""

    _attr_supported_color_modes = {ColorMode.COLOR_TEMP, ColorMode.RGB}
    _attr_min_color_temp_kelvin = MIN_KELVIN
    _attr_max_color_temp_kelvin = MAX_KELVIN

    def __init__(self, entry_id: str, name: str, device: ZenggeLight, mac: str) -> None:
        self._attr_unique_id = entry_id
        self._attr_name = name
        self._device = device

        # Sensible defaults until the first poll fills them in.
        self._attr_color_mode = ColorMode.RGB
        self._attr_brightness = 255
        self._attr_rgb_color = (255, 255, 255)
        self._attr_color_temp_kelvin = MIN_KELVIN
        self._is_on = False
        self._attr_available = True

        identifier = mac or device.host
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, identifier)},
            name=name,
            manufacturer="Briturn",
            model="Zengge Wi-Fi Light",
        )

    # HA calls update() (in an executor) every SCAN_INTERVAL because should_poll
    # is True, keeping our state honest.
    @property
    def should_poll(self) -> bool:
        return True

    @property
    def is_on(self) -> bool:
        return self._is_on

    def update(self) -> None:
        """Poll the bulb and copy its real state into the entity."""
        state = self._device.query()
        if state is None:
            # Unreachable: report unavailable rather than showing a stale/false state.
            self._attr_available = False
            return

        self._attr_available = True
        self._is_on = state.is_on
        self._attr_color_mode = _HA_FROM_MODE[state.mode]
        self._attr_brightness = state.brightness
        self._attr_rgb_color = state.rgb
        self._attr_color_temp_kelvin = state.kelvin

    async def async_turn_on(
        self,
        brightness: int = None,
        color_temp_kelvin: int = None,
        rgb_color=None,
        **kwargs,
    ) -> None:
        # Resolve the target state. A requested colour selects the mode; with no
        # colour requested we keep the current mode and its stored value, so a
        # plain press or a brightness-only change doesn't flip white<->RGB.
        target_brightness = brightness if brightness is not None else self._attr_brightness
        target_mode = self._attr_color_mode
        target_kelvin = self._attr_color_temp_kelvin
        target_rgb = self._attr_rgb_color

        if color_temp_kelvin is not None:
            target_mode = ColorMode.COLOR_TEMP
            target_kelvin = color_temp_kelvin
        elif rgb_color is not None:
            target_mode = ColorMode.RGB
            target_rgb = rgb_color

        lib_mode = _MODE_FROM_HA[target_mode]
        _LOGGER.debug(
            "turn_on %s: mode=%s brightness=%s kelvin=%s rgb=%s",
            self._attr_name, lib_mode.value, target_brightness, target_kelvin, target_rgb,
        )

        try:
            await self.hass.async_add_executor_job(
                self._device.set_light, True, lib_mode,
                target_brightness, target_rgb, target_kelvin,
            )
        except OSError as e:
            _LOGGER.warning("Failed to turn on %s (%s): %s", self._attr_name, self._device.host, e)
            return

        # Optimistic update for instant UI feedback; the next poll reconciles.
        self._is_on = True
        self._attr_available = True
        self._attr_brightness = target_brightness
        self._attr_color_mode = target_mode
        self._attr_color_temp_kelvin = target_kelvin
        self._attr_rgb_color = target_rgb
        self.async_write_ha_state()

    async def async_turn_off(self, **kwargs) -> None:
        try:
            await self.hass.async_add_executor_job(self._device.set_light, False)
        except OSError as e:
            _LOGGER.warning("Failed to turn off %s (%s): %s", self._attr_name, self._device.host, e)
            return
        self._is_on = False
        self._attr_available = True
        self.async_write_ha_state()
