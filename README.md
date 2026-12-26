# Reiri Home Assistant Integration

[![hacs_badge](https://img.shields.io/badge/HACS-Custom-41BDF5.svg)](https://github.com/hacs/integration)
[![version](https://img.shields.io/github/v/release/swhebell/reiri_ha)](https://github.com/swhebell/reiri_ha)
[![validate](https://github.com/swhebell/reiri_ha/actions/workflows/validate.yml/badge.svg)](https://github.com/swhebell/reiri_ha/actions/workflows/validate.yml)

Local control of **Daikin VRV / VRF air conditioners** through a **Reiri Home** hub, from Home Assistant. Each indoor unit becomes a climate entity with mode, setpoint, fan speed and swing control, plus sensors for outdoor temperature, filter status, compressor state and faults. Everything runs over your local network; no cloud account or internet connection is needed.

If you have a Reiri hub (Daikin's Reiri Home controller) talking to your VRV system, this integration lets you control every zone from Home Assistant.

## How it Works

The integration establishes a persistent WebSocket connection to the Reiri controller on the local network. The controller announces changes as they happen, and the integration reads the full state once a minute to catch anything missed. It sends commands which the controller translates to the underlying DIII-Net protocol used by the AC units. This allows for direct control without relying on cloud services.

## Key Features

*   **Local Control**: Communicates directly with the controller; no internet connection required.
*   **Auto-Discovery**: Automatically detects connected AC units.
*   **Live Updates**: Changes made on a wall controller or in the Reiri app appear in Home Assistant when the controller announces them, without waiting for the next poll.
*   **Optimistic State Updates**: The Reiri hardware can be slow to acknowledge commands. This integration shows your change immediately, and restores the previous value if the command fails.
*   **Fan & Mode Control**: Supports standard operating modes and unit-specific fan speeds.
*   **Optional Extras**: An off timer, locks for the wall controller, an auxiliary heater sensor and a demand level are available for each unit. They are disabled by default; enable them on the unit's device page.
*   **Tested Hardware**: Verified on a **Daikin VRV** setup with nine indoor units. Compatibility with other Reiri-connected models is not guaranteed. If it works (or doesn't) on your hardware, please say so in [Discussions](https://github.com/swhebell/reiri_ha/discussions) so the compatibility list can grow.

<!-- ha-marketplace:exclude-start -->
## Installation

### Marketplace or HACS (Recommended)

[![Open your Home Assistant instance and open this repository in the Marketplace or HACS.](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=swhebell&repository=reiri_ha&category=integration)

The button opens this repository in the Marketplace on Home Assistant 2026.11 and later, and in HACS on older versions. Or add it by hand:

*   **Home Assistant 2026.11 and later**: go to **Settings > Marketplace**, choose **Add from link** and enter `https://github.com/swhebell/reiri_ha`. Home Assistant asks you to connect a GitHub account first if you have not already.
*   **Home Assistant 2026.10 and earlier**: add `https://github.com/swhebell/reiri_ha` as a Custom Repository in HACS, with type Integration.

Then install it, and restart Home Assistant if prompted.

### Manual

1.  Copy the `custom_components/reiri` folder to your `config/custom_components/` directory.
2.  Restart Home Assistant.
<!-- ha-marketplace:exclude-end -->

## Configuration

Add the integration via **Settings > Devices & Services** by searching for **Reiri**.

Required information:
*   **IP Address**: The local IP address of the Reiri hub.
*   **Credentials**: Reiri username and password.

If the hub's address or your password changes, choose **Reconfigure** from the integration's menu. Your entities and their history are kept.

## Heating and Cooling on a Shared Outdoor Unit

On a heat pump system, the indoor units connected to one outdoor unit all heat or all cool. One of them is the cool/heat master, which is chosen on a wall controller, not in Reiri. The others follow it. They can be turned on and off and set to fan or dry by themselves, but asking one to heat while its master is cooling (or the reverse) gives an error naming the master. Change the master, or change all the units in one action.

## Known Limitations

**Room Temperature**: The current temperature comes from the unit's return-air sensor, which measures moving air properly only while the fan runs. With the fan off it can read several degrees high. Use a separate room sensor for automations that depend on the temperature while a unit is off.

**State Update Latency**: The controller takes a few seconds to confirm most changes, and about 30 seconds for fan speed. It can occasionally take longer. After a command, Home Assistant shows the requested value until the controller confirms it, or for up to 60 seconds. Fan speed changes, which the controller sometimes drops, are checked and sent again if needed, for up to three minutes.

## Alternatives

If this integration does not meet your requirements, the following alternatives for controlling Daikin VRV/VRF systems exist (note: these have not been tested or verified):

*   **Modbus via DCPA01**: The Daikin DCPA01 is an official DIII-Net to Modbus RTU adapter. It may be possible to interface with this adapter using a Modbus USB stick or Ethernet gateway.
*   **Direct DIII-Net Connection**: The underlying F1/F2 bus protocol is proprietary. Community projects (e.g., P1P2Serial) exist that attempt to reverse-engineer this protocol, though this approach requires custom hardware and carries higher implementation complexity.

## Changelog

### 1.5.0
*   Support the `climate.turn_on`, `climate.turn_off` and `climate.toggle` actions, which were refused. Turning a unit on keeps its last mode.
*   Add **Reconfigure**, to change the hub's address or credentials without removing the integration.
*   Identify the hub by its MAC address instead of its IP address, and show its model and firmware version. Existing setups are converted automatically.
*   Create climate entities for air conditioners only, not for other devices connected to the hub.
*   Hide the swing control on units that do not report a louvre position.
*   Add an auxiliary heater sensor, disabled by default.

### 1.4.0
*   Units that share an outdoor unit now follow its cool/heat master, as in the Reiri app. Asking such a unit for the opposite of the shared mode gives an error that names the master.
*   Show the outdoor temperature as unknown when a unit has no reading, instead of 0 degrees.
*   Show whether each unit is cooling, heating, drying, running its fan, idle or defrosting.
*   Add a fault sensor for each unit, with the active codes as an attribute.
*   Add a button that resets the filter reminder.
*   Add an off timer, wall controller locks and an experimental demand level sensor, all disabled by default.

### 1.3.0
*   Requires Home Assistant 2026.8 or later. This has been the case since 1.2.2 but was not declared.
*   Use the changes the controller announces instead of polling every 30 seconds. The full state is still read once a minute as a safety net.
*   Show a unit as unavailable when the controller loses contact with it, stops listing it, or cannot be reached.
*   Restore the previous value and report an error when a command fails, instead of showing the new value for a minute.
*   Check that fan speed changes were applied, and send them again up to three times if the controller dropped them.
*   Honour `hvac_mode` in the `climate.set_temperature` action, so mode and temperature can be set together. When the mode changes, show the setpoint of the new mode.
*   Ask for new credentials when the password is changed while the integration is running, instead of retrying the old one.
*   Report a login timeout as a connection problem, not as wrong credentials.
*   Close the connection when Home Assistant shuts down.

### 1.2.6
*   Generate the RSA key used to connect to the controller in a background thread instead of on Home Assistant's event loop, and reuse it when reconnecting. Previously every connection could briefly freeze Home Assistant, for a second or more on low-power hardware such as a Raspberry Pi.
*   Close the connection when setup or the handshake fails, or when the controller does not reply in time. Connections left open could use up the controller's few sessions and make it stop responding.
*   Apply the reply timeout to the whole wait. Previously every unrelated message from the controller restarted it, so a lost reply could block updates and commands indefinitely.
*   Keep spaces in the username and password when logging in.
*   Declare the integration's category and connectivity, so it can be found with the Marketplace filters.
*   Update the installation steps for the Marketplace, which replaces HACS from Home Assistant 2026.11.

### 1.2.5
*   Stop listing `cryptography` in the manifest requirements. Home Assistant core already provides it, and current hassfest rejects custom integrations that list it. No change in behaviour: the integration used the copy bundled with Home Assistant before, and still does.

### 1.2.4
*   Add a brand icon. Home Assistant 2026.3 and later shows it on the integration and device pages.
*   Pass hassfest and HACS validation (sorted manifest keys, config-entry-only schema declaration). Validation now runs in GitHub Actions on every push.
*   Add a GitHub issue template and enable Discussions.

### 1.2.3
*   Reject adding the same controller twice. Existing entries adopt the controller IP as their unique ID on next start.
*   Raise an authentication failure (with a Re-authenticate flow) when the controller rejects the stored credentials, instead of silently failing setup. The controller's 3-second login block after a failed attempt is treated as transient and retried.
*   Report current and target temperature as unknown, rather than 0.0, when the controller does not provide a value.
*   Match controller replies by parsed command name instead of substring search on the raw message, so unsolicited pushes cannot be mistaken for a reply.

### 1.2.2
*   Use `via_device_id` instead of the deprecated `via_device` key when linking AC unit devices to the controller. Fixes the deprecation warning logged by Home Assistant 2026.8 and later (support is removed in 2027.8).

### 1.2.1
*   Handle the websockets `ClientConnection` API missing the `.closed` attribute.

### 1.2
*   Reduce log spam and improve reliability under a slow controller.

### 1.1.0
*   Add swing/flap control.
*   Fix temperature setting.
*   Improve error handling.

### 1.0.9
*   Fix `AttributeError` when `fanstep` is missing from point data.

## Development

*   [docs/BACKLOG.md](docs/BACKLOG.md) - open items from the code review, by priority.
*   [docs/RESEARCH.md](docs/RESEARCH.md) - Reiri hardware, protocol findings, other implementations and sources.
*   A virtualenv with `homeassistant` and `pytest` lives in `venv/`. `python -m py_compile custom_components/reiri/*.py` is the minimum check.
*   Tests run the integration in Home Assistant against a fake hub. They need Python 3.14: `pip install -r requirements_test.txt`, then `python -m pytest`.
*   The tests, hassfest and HACS validation run in GitHub Actions on every push and weekly (Mondays, 03:00 UTC), always against the latest upstream actions. A rule change upstream can therefore turn `main` red without any code change.
*   Keep the `requirements` in `manifest.json` compatible with Home Assistant core: do not list packages core already depends on (for example `cryptography`), do not pin an exact version of a package core ships (use a minimum version, `>=`, instead), and keep specifiers within core's pins and constraints. Hassfest checks all three.

## License

MIT. See [LICENSE](LICENSE) for details.
