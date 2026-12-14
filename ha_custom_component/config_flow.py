"""Config flow: scan an IP range for Zengge devices and add one.

Two steps:
  1. "user"          — the person enters a range to scan.
  2. "select_device" — they pick a discovered device, name it, and choose its
                       type (light or plug).

All user-facing text lives in translations/en.json (and strings.json), so the
screens read cleanly instead of showing raw field keys.
"""

from __future__ import annotations

import logging
import subprocess
from typing import Any, Dict, List, Optional

import voluptuous as vol

from homeassistant import config_entries
from homeassistant.helpers import selector

from .const import DOMAIN, CONF_MAC, CONF_IP, CONF_NAME, CONF_TYPE
from . import zengge

_LOGGER = logging.getLogger(__name__)

DEFAULT_RANGE = "192.168.68.100-110"


def _arp_mac(ip: str) -> str:
    """Best-effort MAC lookup for an IP from the kernel ARP table (Linux)."""
    try:
        out = subprocess.run(
            ["ip", "neigh", "show", ip],
            capture_output=True, text=True, check=False,
        ).stdout
    except Exception:
        return ""
    for line in out.splitlines():
        parts = line.split()
        if len(parts) >= 5 and parts[0] == ip and parts[3] == "lladdr":
            return parts[4]
    return ""


def _scan(spec: str) -> List[Dict[str, str]]:
    """Return [{ip, mac}] for every Zengge device found in `spec` (blocking)."""
    return [{"ip": ip, "mac": _arp_mac(ip)} for ip in zengge.discover(spec)]


def _valid_spec(spec: str) -> bool:
    """True for 'a.b.c' or 'a.b.c.first-last'."""
    parts = spec.split(".")
    return (len(parts) == 4 and "-" in parts[3]) or len(parts) == 3


class BriturnConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    VERSION = 1

    def __init__(self) -> None:
        self._discovered: List[Dict[str, str]] = []

    async def async_step_user(self, user_input: Optional[Dict[str, Any]] = None):
        errors: Dict[str, str] = {}
        default_spec = DEFAULT_RANGE

        if user_input is not None:
            spec = user_input["prefix"].strip()
            default_spec = spec
            if not _valid_spec(spec):
                errors["prefix"] = "invalid_prefix"
            else:
                self._discovered = await self.hass.async_add_executor_job(_scan, spec)
                if not self._discovered:
                    errors["base"] = "no_devices"
                else:
                    return await self._async_show_select()

        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema(
                {vol.Required("prefix", default=default_spec): selector.TextSelector()}
            ),
            errors=errors,
        )

    async def _async_show_select(self):
        """Second step: choose which discovered device to add."""
        options = [
            selector.SelectOptionDict(value=d["ip"], label=f"{d['ip']}  ({d['mac'] or 'no MAC'})")
            for d in self._discovered
        ]
        return self.async_show_form(
            step_id="select_device",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_IP): selector.SelectSelector(
                        selector.SelectSelectorConfig(options=options, mode=selector.SelectSelectorMode.DROPDOWN)
                    ),
                    vol.Required(CONF_NAME): selector.TextSelector(),
                    vol.Required(CONF_TYPE, default="light"): selector.SelectSelector(
                        selector.SelectSelectorConfig(
                            options=[
                                selector.SelectOptionDict(value="light", label="Light (colour / white bulb)"),
                                selector.SelectOptionDict(value="switch", label="Plug / switch (on-off only)"),
                            ],
                            mode=selector.SelectSelectorMode.LIST,
                        )
                    ),
                }
            ),
            description_placeholders={"count": str(len(self._discovered))},
        )

    async def async_step_select_device(self, user_input: Dict[str, Any]):
        ip = user_input[CONF_IP]
        mac = next((d.get("mac", "") for d in self._discovered if d["ip"] == ip), "")

        # Prefer the MAC as the unique id so the entry survives DHCP IP changes.
        await self.async_set_unique_id(mac or ip)
        self._abort_if_unique_id_configured()

        return self.async_create_entry(
            title=user_input[CONF_NAME],
            data={
                CONF_IP: ip,
                CONF_MAC: mac,
                CONF_NAME: user_input[CONF_NAME],
                CONF_TYPE: user_input[CONF_TYPE],
            },
        )
