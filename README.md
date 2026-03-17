# Briturn Zengge 2014 Home Assistant Integration

This folder contains everything needed to control Briturn/Zengge Wi‑Fi plugs
that speak the 2014 Zengge protocol (TCP port 5577) and integrate them with
Home Assistant.

## Contents

- `briturn_test.py` – low‑level test tool for the Zengge 2014 protocol
- `briturn_bridge.py` – HTTP bridge that maps plug names to IPs (via MAC) and
  exposes `/briturn/<Name>/(on|off)` endpoints
- `briturn_discover.py` – LAN scanner that finds Zengge plugs and prints
  `{ip, mac}` JSON
- `ha_custom_component/` – Home Assistant custom integration `briturn`:
  - `__init__.py` – Zengge helpers and HA entry setup
  - `const.py` – shared constants
  - `config_flow.py` – UI flow that scans the LAN for plugs and lets you
    select and name them
  - `switch.py` – switch entity that controls each plug and exposes a proper
    HA Device

## 1. Onboarding flow: Briturn app → Wi‑Fi → Home Assistant

These plugs **must first be joined to your Wi‑Fi** by the vendor app before
any of the scripts or the HA integration can see them.

### 1.1. Use the Briturn app to onboard each plug

For each brand‑new or reset plug:

1. Plug it in and put it in pairing mode (follow the Briturn app instructions).
2. In the **Briturn app**:
   - Let it **discover** the plug (usually via a temporary AP or Bluetooth).
   - Enter your **home Wi‑Fi SSID and password** so the plug joins your LAN.
   - Optionally give it a name inside the app (this name is only for the app).

Once this is done, the plug will have:

- An IP address on your LAN (e.g. `192.168.5.81`),
- A TCP listener on port **5577** speaking the Zengge 2014 protocol.

Only after this step can you:

- Talk to the plug with `briturn_test.py`,
- Discover it with `briturn_discover.py`,
- Or add it via the Home Assistant `briturn` integration.

### 1.2. Test a plug directly

Once a plug has joined your Wi‑Fi (e.g. via the Briturn app):

```bash
python3 briturn_test.py 192.168.5.81 on
python3 briturn_test.py 192.168.5.81 off
python3 briturn_test.py 192.168.5.81 query
```

If these work, the plug is reachable via the Zengge 2014 protocol.

## 2. Discover plugs on the LAN

`briturn_discover.py` scans a `/24` subnet for Zengge plugs on port 5577 and
returns a JSON array of `{ip, mac}` objects.

Usage:

```bash
python3 briturn_discover.py           # scans 192.168.5.0/24 by default
python3 briturn_discover.py 192.168.5 # explicit prefix
```

This is useful for quickly finding all plugs and their MAC addresses.

## 3. Optional bridge: control by name over HTTP

`briturn_bridge.py` runs a tiny HTTP server that:

- Maintains a list of plugs by `{ name, mac }`.
- Resolves `MAC → IP` using `ip neigh` and a quick ping sweep when needed.
- Reuses the Zengge helpers from `briturn_test.py` to send the on/off commands.
- Exposes:
  - `POST /briturn/<Name>/on`
  - `POST /briturn/<Name>/off`

Example `PLUGS` config inside `briturn_bridge.py`:

```python
PLUGS = [
    {"name": "maki", "mac": "08:65:F0:0F:C9:FF"},
    {"name": "dani", "mac": "08:65:F0:0F:BB:9D"},
]
```

Run the bridge:

```bash
python3 briturn_bridge.py
```

Then test:

```bash
curl -X POST "http://127.0.0.1:8081/briturn/maki/on"
curl -X POST "http://127.0.0.1:8081/briturn/maki/off"
```

You can wire these endpoints into Home Assistant via `command_line` or
`rest_command` switches if you prefer a simple HTTP bridge instead of a
full custom component.

## 4. Home Assistant custom integration

The recommended way is to use the `briturn` custom integration so the plugs
show up as proper Devices and can be used in automations.

### 4.1. Install the custom component

Copy the `ha_custom_component/` contents into your HA config under
`custom_components/briturn/`, e.g.:

```text
/config/custom_components/briturn/__init__.py
/config/custom_components/briturn/const.py
/config/custom_components/briturn/config_flow.py
/config/custom_components/briturn/switch.py
```

Restart Home Assistant.

### 4.2. Configure HTTP / trusted proxies (reverse proxy setups)

If HA is behind a reverse proxy (Apache/Nginx), in your `configuration.yaml`
add or adjust:

```yaml
http:
  use_x_forwarded_for: true
  trusted_proxies:
    - 127.0.0.1
    - 192.168.5.100  # your proxy / host IP
```

Restart Home Assistant after changes.

### 4.3. Add plugs via the UI

In Home Assistant:

1. Go to **Settings → Devices & services → + Add Integration**.
2. Search for **“Briturn Zengge Plugs”**.
3. Enter your subnet prefix (e.g. `192.168.5`) and start the scan.
4. When the scan completes, pick a discovered plug from the list and give it
   a friendly name (e.g. `maki`, `dani`).
5. Repeat the integration flow for each additional plug you want to add.

Each plug becomes:

- A **Device** (with Device Info) named as you chose.
- A **switch entity** you can use in dashboards and automations.

### 4.4. Renaming and automations

After adding plugs:

- You can rename the **Device** and the **switch entity** from the HA UI.
- The devices appear in **device‑based automations**, so you can do things
  like “When sun sets, turn on `maki`.”

## 5. TLS and remote access notes (optional)

In our setup we (example only, adapt to your environment):

- Ran Home Assistant on `http://127.0.0.1:8123`.
- Terminated TLS on Apache with a Let’s Encrypt certificate.
- Exposed HA at `https://your-public-domain.example:10443/` and used that URL as
  `external_url` in `configuration.yaml`:

```yaml
homeassistant:
  external_url: "https://your-public-domain.example:10443"
  internal_url: "http://127.0.0.1:8123"
```

And the Apache vhost (simplified) looked like:

```apache
<IfModule mod_ssl.c>
<VirtualHost *:10443>
    ServerName your-public-domain.example

    <Proxy *>
        Require all granted
    </Proxy>

    ProxyPreserveHost On

    ProxyPass "/api/websocket"  "ws://127.0.0.1:8123/api/websocket"
    ProxyPassReverse "/api/websocket"  "ws://127.0.0.1:8123/api/websocket"

    ProxyPass "/"  "http://127.0.0.1:8123/" upgrade=websocket connectiontimeout=5 timeout=60 keepalive=on
    ProxyPassReverse "/"  "http://127.0.0.1:8123/"

    <Location />
        RequestHeader set X-Forwarded-Proto "https"
        RequestHeader set X-Forwarded-Port "10443"
    </Location>

    SSLCertificateFile /etc/letsencrypt/live/your-public-domain.example/fullchain.pem
    SSLCertificateKeyFile /etc/letsencrypt/live/your-public-domain.example/privkey.pem
    Include /etc/letsencrypt/options-ssl-apache.conf
</VirtualHost>
</IfModule>
```

This allows Home Assistant mobile apps to connect at
`https://your-public-domain.example:10443` without dealing with subpaths like `/ha/`.

