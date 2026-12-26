# Backlog

Open items from the September 2026 code review and the ecosystem research in
[RESEARCH.md](RESEARCH.md). Numbers in brackets are the original review item
numbers, kept so discussion threads stay traceable. Items are grouped by
priority, not by area. Status as of 10 September 2026, except the Done table
and the catalog review note under Publicity, updated on 26 December 2026.

## Done

| Item | Shipped in |
|---|---|
| [1] Reject duplicate controllers; unique ID on config entries | 1.2.3 |
| [3] Missing temperatures report as unknown, not 0.0 | 1.2.3 |
| [9] `ConfigEntryAuthFailed` plus reauth flow; `block_period` treated as transient | 1.2.3 |
| [13] Match hub replies on parsed command name, not substring | 1.2.3 |
| [22] hassfest and HACS validation workflows; issue template | 1.2.4 |
| [23] Brand icon (served locally by HA 2026.3+) | 1.2.4 |
| `via_device` to `via_device_id` migration | 1.2.2 |
| hassfest `requirements` rule: `cryptography` dropped from the manifest (core provides it) | 1.2.5 |
| RSA key generation moved off the event loop and reused across reconnects (catalog review request) | 1.2.6 |
| Close the socket on failed connect, failed first refresh and reply timeout ([12]) | 1.2.6 |
| Reply timeout covers the whole wait instead of restarting on every push | 1.2.6 |
| Spaces in usernames and passwords no longer stripped at login | 1.2.6 |
| Marketplace `categories` and `connectivity` in the manifest; README install steps | 1.2.6 |
| State from `cos` pushes, with a full list every 60 s as a resync | 1.3.0 |
| Fan speed changes checked after 45 s and re-sent up to three times | 1.3.0 |
| [16] Entity availability, including the hub's `comm_stat` flag | 1.3.0 |
| Failed commands restore the previous value and raise an error | 1.3.0 |
| `climate.set_temperature` honours `hvac_mode` | 1.3.0 |
| Credentials rejected while running start the reauth flow; login timeouts are connection errors | 1.3.0 |
| [6] Latch as a named constant on a monotonic clock, released on confirmation | 1.3.0 |
| [11] Duplicate failure logging removed; backoff kept to protect the hub's session pool | 1.3.0 |
| [17] Tests against a fake hub, run in GitHub Actions | 1.3.0 |
| Minimum Home Assistant version (2026.8, for `via_device_id`) declared in `hacs.json` | 1.3.0 |

## High priority

- **Domain clash with jamiepenney/reiri.** Both integrations declare domain
  `reiri`. Open an issue on their repo proposing coordination: a rename on
  their side, or merging effort. This project is older and released, so it has
  the stronger claim to the domain. The Marketplace refuses to install two
  repositories with the same domain, so users can only have one of them.
- **Respect the hub's session pool.** The hub goes silent for minutes if too
  many sessions are opened. Sessions are closed on unload and, since 1.2.6, on
  failed setup and timeouts; backoff is capped at five minutes. Still to do:
  audit config-flow validation, which opens and closes a second session while
  the integration is running.

- **Outdoor temperature of 0 is not a reading.** A unit without one reports
  `otemp: 0`, shown as 0 degrees. Report unknown, without hiding a real 0:
  compare with the other units, or require the unit to have reported non-zero.
- **Units that follow another unit's mode.** Where `ch_master` is false the
  vendor app sends `mode: "T"`, never `C` or `H`. We send `C`/`H`. Test what the
  hub does with each, then offer only the modes such a unit can use.
- **Fault sensor.** Expose `error` and `alert` (`{code: bool}`) per unit as a
  problem sensor with the active codes as an attribute.

## Medium priority

- **Reset filter button.** Send `cl_filter: "on"`, as the vendor app does.
- **More unit state.** `hvac_action` (cooling, heating, fan, idle, defrosting)
  from `fan`, `thermo`, `defrost` and `actual_mode`; `th_step` as a diagnostic
  sensor, disabled by default.
- **Off timer and wall controller locks.** Number and switch entities for
  `off_timer`/`off_duration` and the `*_proh` fields, disabled by default.
- **[7] Setpoint limits and step.** Expose `min_temp`, `max_temp` and
  `target_temperature_step` from `csp_range`/`hsp_range` and `sp_step`, which
  every unit reports. Pick the range by active mode.
- **[8] Entity naming.** Adopt `_attr_has_entity_name = True`; climate entity
  name `None`, sensors named "Filter", "Compressor", "Outdoor temperature".
  Changes friendly names for existing users, so ship in a minor release with a
  changelog warning.
- **[2] Standard fan mode constants.** Use `FAN_AUTO`, `FAN_LOW`, `FAN_MEDIUM`,
  `FAN_HIGH` for the modes that map, keep `medium-low`/`medium-high` custom.
  Gets translations and icons in the UI. Also [20]: replace the two if-chains
  with one dict pair as already done for HVAC modes.
- **[5] Swing capability default.** `flap_cap.D` defaults to 3 when missing,
  so units without louvre data get a swing selector that does nothing. Hide
  swing unless the capability is explicitly reported.
- **[10] Reconfigure flow.** Let the user change the hub IP without deleting
  the entry.
- **[21] Diagnostics.** Add `diagnostics.py` dumping the redacted point list so
  bug reports carry the data shapes that have caused most issues.
- **`temp` is the return-air sensor.** Reads high while the fan is off.
  Document in the README; consider an attribute flagging the reading as stale
  when `fan` is `off`.

## Low priority

- **Two hubs would share one controller device.** The controller identifier is
  the constant `(DOMAIN, "controller")`. Make it unique per config entry, with
  a device registry migration.
- **[4] Setpoint behaviour in auto/dry/fan modes.** `sp` is `null` in
  `mplist` on this hardware, so target temperature is unknown outside cool and
  heat. Decide whether to show a low/high range in auto or hide the setpoint.
- **[14] Comment the SHA1 OAEP padding** as dictated by the hub so nobody
  "fixes" it.
- **[15] `PARALLEL_UPDATES = 0`** in each platform, since the client already
  serialises behind a lock.
- **[18] Typing and `entry.runtime_data`.** Type the constructors, replace the
  `hass.data` dict with a typed `ReiriConfigEntry`. Drop the no-op
  `CONNECTION_CLASS` (already removed in 1.2.3).
- **[19] Lazy logging.** Replace f-string log calls in `reiri_client.py` with
  `%s` formatting.
- **UDP discovery on 52001.** The hub broadcasts on UDP 52001. Characterise the
  packet and, if usable, add discovery to the config flow.
- **`F10` controllers.** Payloads are wrapped in an `msm` envelope with an
  active-site field. Not handled; no known user yet.
- **Screenshots in the README.** Climate card and device page.

## Publicity (not code)

- Reply in the June 2024 Home Assistant community thread linking the repo.
- Post in Share your Projects and r/homeassistant. Drafts are in the local,
  gitignored `dev_tools/announcement_drafts.md`; include model numbers DCPH01,
  DCPH02, DCPA01.
- Get into the Marketplace catalog. HACS became the built-in Marketplace in
  Home Assistant 2026.11; submissions still go through hacs/default. Our PR,
  hacs/default#10821, got one change request on 20 October 2026 (RSA key
  generation on the event loop, fixed in 1.2.6) and was closed as stale on
  26 November 2026. Replied on 26 December 2026 with the 1.2.6 release and
  validation runs, asking to reopen it. Waiting on the reviewer; do not chase.
- GitHub disables the Validate workflow after 60 days without repository
  activity (it did in December 2026). Re-enable it with
  `gh workflow enable validate.yml` before relying on it for a release.
- The catalog PR's checks clone this repo's default branch and run `ghcr.io/home-assistant/hassfest:latest` on it, so
  keep `main` green, and do not add any other file whose name ends in
  `manifest.json` (the hassfest job requires exactly one). HACS also asks for
  each release to be created after the validation actions have passed.
