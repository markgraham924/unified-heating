# Heating dashboard, CLI and client access

The HA dashboard is at `/unified-heating/overview`. **Overview** explains household and room decisions. **Electric and drying** offers per-room buttons. **Diagnostics** shows relay feedback, measured energy, commissioning flags and observed comfort and cycling. A paid boost button asks for confirmation. To choose a duration, use the named action under Diagnostics, an authorised Assist client or the CLI.

The dashboard and Assist scripts call the same `unified_heating` services. An action returns the controller's status or an error explaining its refusal. Admin commissioning is intentionally excluded. Devices that have not passed commissioning cannot be enabled by a boost or a voice request. The eight legacy or raw relay entity exclusions apply only to the targeted heating outputs. The Utility towel relay is also excluded from direct Alexa control. Entity exposure controls voice discovery. An administrator or generic action client with write access can still address a relay by ID. Use scoped household clients and retain the local shutoff guards. Local Shelly Off remains available. The SONOFF is mounted on the Rear Ensuite radiator. The spare Bosch head is detached. The owner confirmed it is now in the Kitchen for air measurement and that the standalone Kitchen probe moved to Utility. Both retain their historical entity IDs. Diagnostics shows the actual HA entity and whether the integration has a verified reading from its new location. A confirmed physical move alone does not make an old reading fresh. The towel rails have manual water-side valves. Their openings are not reported to HA, and their actual hydraulic flow is unmeasured. Do not treat an element being available as proof of water flow.

## CLI

Set `HA_URL` to your own HA origin, and provide `HA_TOKEN` through the environment from your existing protected credential store. Keep that token out of shell history. Use HTTPS on remote networks. From the source tree, common commands are:

```text
python cli/heating.py status
python cli/heating.py start_boost --room rear_ensuite --minutes 15
python cli/heating.py cancel_boost --room rear_ensuite
python cli/heating.py request_drying --room utility
python cli/heating.py front_override --minutes 30
```

A status request is read-only. The others request real control. The Home Assistant plugin exposes these as named scripts through its conversation assistant (for example `script__unified_heating_status`). Connected clients may need their action catalogue refreshed. Native tool discovery confirms HA availability; verify a read-only status request on each remote client before relying on it.

## Metrics

CH starts are witnessed flame ignitions attributed to central heating within 30 seconds and outside domestic hot water. The last run is the length of a complete observed CH flame segment. The dashboard also shows CH observation minutes for interpreting partial days. Below-target minutes use each room's effective target and exclude unknown measurements. Daily electricity is summed from positive observed increments on the Rear Ensuite and Utility Shelly meters. An unmetered Front Ensuite rail has relay feedback only. No metric estimates a missing interval after an HA restart.

## UI installation

Install Python dependencies `requests`, `websocket-client` and `PyYAML`. After preparing a local HA configuration share and environment values `HA_CONFIG_DIR`, `HA_URL`, and `HA_TOKEN`, run `python ui/install_ui.py`. It validates the package, reloads scripts if changed, installs the storage dashboard, explicitly exposes the bounded scripts and checks native MCP discovery. It does not restart HA or invoke a heater. Previous definitions and exposure lists are backed up under the HA configuration's `codex_backups` directory. To change the generated package or dashboard, edit `build_ui.py`, regenerate and run `python ui/test_ui.py`.
