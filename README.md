# Briturn / Zengge Home Assistant integration

Control Briturn / Zengge Wi-Fi **lights** (RGB + tunable white) and **plugs**
that speak the Zengge "2014" protocol (TCP port **5577**), and integrate them
with Home Assistant.

Everything — the Home Assistant integration and the standalone dev tools —
shares a single protocol library (`ha_custom_component/zengge.py`), so the wire
format lives in exactly one place.

## Contents

- `ha_custom_component/` — the Home Assistant custom integration `briturn`:
  - `zengge.py` — **the protocol library**: frame building, state parsing,
    colour-temperature maths, a `ZenggeLight` device wrapper (query / set, with
    retries), and a tuned LAN `discover()`. No Home Assistant dependency, so the
    standalone tools import it too.
  - `light.py` — light entity (on/off, brightness, RGB, colour temperature),
    with 30 s polling so it reflects changes made from the app / a remote / a
    power cut, and marks the bulb *unavailable* when it can't be reached.
  - `switch.py` — plug entity (on/off), also polled.
  - `config_flow.py` — the UI flow that scans for devices and adds one.
  - `__init__.py`, `const.py` — setup and shared constants.
  - `manifest.json` — integration metadata.
  - `strings.json`, `translations/en.json` — the add-device screen text.
- `briturn_test.py` — low-level CLI for poking a single device.
- `briturn_discover.py` — LAN scanner that prints `{ip, mac}` JSON.
- `briturn_bridge.py` — tiny HTTP bridge mapping names to on/off endpoints.

## 1. Onboard each device with the Briturn app first

A brand-new or reset device **must be joined to your Wi-Fi by the Briturn app**
before anything here can see it.

1. Plug it in and put it in pairing mode (per the Briturn app).
2. In the Briturn app, let it discover the device and enter your **2.4 GHz**
   Wi-Fi SSID and password so it joins your LAN.

Once joined it has an IP on your LAN and listens on TCP port **5577**.

### Quick test from the command line

```bash
python3 briturn_test.py 192.168.68.100 query     # show decoded state
python3 briturn_test.py 192.168.68.100 on
python3 briturn_test.py 192.168.68.100 off
python3 briturn_test.py 192.168.68.100 white 4000      # 4000 K white
python3 briturn_test.py 192.168.68.100 rgb ff 00 00    # red
python3 briturn_test.py 192.168.68.100 raw  81 8a 8b   # send exact bytes
```

If `query` returns a decoded state, the device is reachable.

## 2. Discover devices on the LAN

`briturn_discover.py` probes the protocol directly (no ping sweep needed) and
prints `{ip, mac}` JSON. It accepts either a whole `/24` or a range — a range
is faster:

```bash
python3 briturn_discover.py 192.168.68            # whole /24
python3 briturn_discover.py 192.168.68.100-135    # just that range
```

Note on scanning: a flat all-at-once connect burst is sub-second but
*unreliable* — these cheap Wi-Fi chips drop connections under a SYN flood and
get missed. The scanner therefore uses **moderate concurrency plus a few
per-host retries** (defaults in `zengge.py`: `SCAN_WORKERS=40`,
`SCAN_TIMEOUT=0.35`, `SCAN_ATTEMPTS=3`), which finds every device on a `/24` in
a handful of seconds and a typical range in ~2–3 s.

## 3. Home Assistant custom integration

### 3.1 Install

Copy the integration into your HA config under `custom_components/briturn/`:

```text
/config/custom_components/briturn/
    __init__.py  config_flow.py  const.py  light.py  switch.py  zengge.py
    manifest.json  strings.json  translations/en.json
```

Then restart Home Assistant.

### 3.2 Add a device via the UI

1. **Settings → Devices & services → + Add Integration**, search **Briturn**.
2. **Find your Briturn devices** — enter the network or range to scan, e.g.
   `192.168.68` (whole network) or `192.168.68.100-110` (a range, faster).
3. **Add a Briturn device** — pick a discovered device, give it a name, and
   choose whether it is a **Light** (colour / white bulb) or a **Plug / switch**
   (on-off only).

Each device becomes a HA **Device** plus a `light` or `switch` entity, usable in
dashboards and automations. The MAC is used as the unique id, so an entry
survives a DHCP IP change (reserve the IP on your router to be safe).

### 3.3 Reverse proxy (optional)

If HA sits behind a reverse proxy, set trusted proxies in `configuration.yaml`:

```yaml
http:
  use_x_forwarded_for: true
  trusted_proxies:
    - 127.0.0.1
    - 192.168.68.100   # your proxy / host IP
```

## 4. Optional HTTP bridge

`briturn_bridge.py` runs a small HTTP server that resolves a plug's current IP
from its MAC and exposes on/off endpoints:

- `POST /briturn/<Name>/on`
- `POST /briturn/<Name>/off`

Configure your plugs in the `PLUGS` list at the top of the file, then:

```bash
python3 briturn_bridge.py
curl -X POST "http://127.0.0.1:8081/briturn/Lounge/on"
```

Useful if you'd rather wire `rest_command` switches than use the full
integration.

## Tests

The protocol library (`ha_custom_component/zengge.py`) has a dependency-free unit
suite covering framing/checksums, the colour-temperature maths and its inverse,
colour-frame building, state parsing, discovery spec expansion, and the
`ZenggeLight` wire behaviour (power-before-colour on turn-on, unavailable on
timeout) via a fake socket. No Home Assistant and no real device needed:

```bash
python3 -m unittest discover -s tests     # stdlib only
python3 -m pytest tests                   # if you have pytest
```

## Protocol notes

Frames are a fixed list of bytes plus a 1-byte checksum (the sum of the
preceding bytes). The three used here:

- **Query** `81 8A 8B` → 14-byte state reply.
- **Power** `71 <23 on | 24 off> <F0|0F>`.
- **Colour** `31 R G B W1 W2 <mode>` — mode `F0` = RGB, `0F` = white.

Two behaviours the code is built around:

- Power and colour are **independent registers**, and a colour frame does not
  reliably power the device on across all firmware, so a turn-on always sends an
  explicit power-on first, then the colour frame.
- The device's white/RGB mode is chosen by the **mode byte we send**, not by
  "whichever value happens to be set", so Home Assistant's reported colour mode
  and the device always agree.
