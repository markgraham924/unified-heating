# Local device bindings

The public edition contains documentation-only network addresses, locally administered example MAC addresses and a sample Zigbee address. It starts with all hardware commissioning flags off. Keep your local replacements outside public version control. Device names and addresses are separate from credentials, which the CLI and deployment helpers obtain from environment variables.

| Location | Values to replace for a new home |
| --- | --- |
| `custom_components/unified_heating/controller.py` | Room thermostat and air sensor entity IDs, both resident entities, boiler signals and the tariff feed. Review the recorded move date and pre-move sample protection if your probes have never moved. |
| `custom_components/unified_heating/bosch.py` | Bosch zone mappings, native programme assumptions and shared detached-head setup. Confirm native expiry independently of Home Assistant. |
| `custom_components/unified_heating/ems.py` | Local EMS gateway address and actual boiler telemetry schema. The adapter uses read-only HTTP requests. |
| `custom_components/unified_heating/electric.py` and `tracking.py` | Shelly relay identity, local address and optional energy meter bindings. |
| `custom_components/unified_heating/sonoff.py` and `valve_mqtt.py` | Actual mounted valve's entity prefix and scoped Zigbee2MQTT topic. Verify timer support, expiry and restoration. |
| `custom_components/unified_heating/kitchen.py` and `commissioning/kitchen_fan_guard.js` | All three local devices, MQTT topic, boiler data endpoint and validated equipment feedback. This guard is tied to the tested plinth equipment and protection layout. |
| `ui/build_ui.py` | Dashboard metering entities. Regenerate UI YAML when bindings change. |

Set the Kitchen offset to 0°C in integration options for the released household policy. Leave a path uncommissioned until its local timer, verified Off state, feedback and physical protection meet the commissioning checks for that installation. For a new installation, retain native boiler and appliance controls throughout commissioning.
