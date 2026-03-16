from __future__ import annotations

import logging
import socket
import subprocess
import time
from typing import Any, Dict, List, Optional

import voluptuous as vol

from homeassistant import config_entries
from homeassistant.core import HomeAssistant, callback

from .const import DOMAIN, CONF_MAC, CONF_IP, CONF_NAME, ZENGGE_PORT
from . import build_query_cmd

_LOGGER = logging.getLogger(__name__)


def _send_query(ip: str) -> bool:
    cmd = build_query_cmd()
    try:
        with socket.create_connection((ip, ZENGGE_PORT), timeout=0.4) as s:
            s.settimeout(0.4)
            s.sendall(cmd)
            time.sleep(0.05)
            resp = s.recv(64)
    except (OSError, socket.timeout):
        return False

    if not resp or len(resp) < 6:
        return False
    return resp[0] == cmd[0]


def _arp_mac(ip: str) -> str:
    try:
        out = subprocess.run(
            ["ip", "neigh", "show", ip],
            capture_output=True,
            text=True,
            check=False,
        ).stdout
    except Exception:
        return ""
    for line in out.splitlines():
        parts = line.split()
        if len(parts) >= 5 and parts[0] == ip and parts[3] == "lladdr":
            return parts[4]
    return ""


def _scan_prefix(prefix: str) -> List[Dict[str, str]]:
    devices: List[Dict[str, str]] = []
    for last in range(1, 255):
        ip = f"{prefix}.{last}"
        if _send_query(ip):
            mac = _arp_mac(ip)
            devices.append({"ip": ip, "mac": mac})
    return devices


class BriturnConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    VERSION = 1

    def __init__(self) -> None:
        self._discovered: List[Dict[str, str]] = []

    async def async_step_user(self, user_input: Optional[Dict[str, Any]] = None):
        errors: Dict[str, str] = {}

        if user_input is None:
            return self.async_show_form(
                step_id="user",
                data_schema=vol.Schema(
                    {vol.Optional("prefix", default="192.168.5"): str}
                ),
                errors=errors,
            )

        prefix = user_input["prefix"].strip()
        if prefix.count(".") != 2:
            errors["prefix"] = "invalid_prefix"
            return self.async_show_form(
                step_id="user",
                data_schema=vol.Schema({vol.Optional("prefix", default=prefix): str}),
                errors=errors,
            )

        hass: HomeAssistant = self.hass
        devices = await hass.async_add_executor_job(_scan_prefix, prefix)
        if not devices:
            errors["base"] = "no_devices"
            return self.async_show_form(
                step_id="user",
                data_schema=vol.Schema({vol.Optional("prefix", default=prefix): str}),
                errors=errors,
            )

        self._discovered = devices
        # Map real IPs to human-readable labels so vol.In returns the IP.
        options = {
            d["ip"]: f"{d['ip']} ({d['mac'] or 'no-mac'})" for d in devices
        }

        return self.async_show_form(
            step_id="select_device",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_IP): vol.In(options),
                    vol.Required(CONF_NAME): str,
                }
            ),
        )

    async def async_step_select_device(self, user_input: Dict[str, Any]):
        ip = user_input[CONF_IP]
        name = user_input[CONF_NAME]

        mac = ""
        for d in self._discovered:
            if d["ip"] == ip:
                mac = d.get("mac", "")
                break

        unique_id = mac or ip
        await self.async_set_unique_id(unique_id)
        self._abort_if_unique_id_configured()

        data = {CONF_IP: ip, CONF_MAC: mac, CONF_NAME: name}
        return self.async_create_entry(title=name, data=data)

    @staticmethod
    @callback
    def async_get_options_flow(config_entry):
        return BriturnOptionsFlowHandler(config_entry)


class BriturnOptionsFlowHandler(config_entries.OptionsFlow):
    def __init__(self, entry: config_entries.ConfigEntry) -> None:
        self._entry = entry

    async def async_step_init(self, user_input=None):
        return self.async_create_entry(title="", data={})

