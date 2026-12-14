"""Shared constants for the Briturn integration."""

DOMAIN = "briturn"

# Config-entry data keys.
CONF_MAC = "mac"
CONF_IP = "ip"
CONF_NAME = "name"
CONF_TYPE = "type"

# Entity type the user picks in the config flow (-> which platform to set up).
CONF_TYPE_OPTIONS = {
    "switch": "Switch",
    "light": "Light",
}

ATTR_DEVICE_LIST = "devices"

# TCP port the Zengge 2014 protocol listens on.
ZENGGE_PORT = 5577
