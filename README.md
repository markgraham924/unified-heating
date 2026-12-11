# Unified Heating

Home Assistant coordinates household heating exceptions while Bosch owns the occupied rooms' schedules. The public release contains the integration, dashboard, CLI, guard protocol, experiments and reproducible report.

**[Read the field report (PDF)](report/unified-heating.pdf)** · [LaTeX source](report/unified-heating.tex) · [Experiment register and figure data](report/data/) · [Versioned release](https://github.com/markgraham924/unified-heating/releases/tag/v1.0.0)

This is a field-tested, site-specific integration. It is distributed with example bindings. A new installation starts in observation mode. The dashboard at `/unified-heating/overview` shows each delivery path's individual commissioning state.

## Operation

Use the dashboard or the exposed `script.unified_heating_*` scripts in Assist. For example, run `script.unified_heating_start_boost` with room `utility` and minutes `10`. The same actions work over HA REST. The CLI in `cli/heating.py` uses HA_URL and HA_TOKEN. Do not store credentials in this repository. Pause releases owned heating requests. Resume enables only commissioned equipment. A normal status read has no side effects.

Away requires both residents out for more than 30 minutes and more than two miles from home, with current GPS reports. Manual preheat lifts the away cap for 60 minutes by default and ends on arrival. The Front Room override temporarily bypasses the 1°C solo-start threshold. Repeated starts do not extend an active operator timer.

Set the Kitchen offset to 0°C in integration options to match the published Dining schedule policy. A Kitchen boost adds 3°C to the effective electric target for ten minutes by default, with a maximum target of 30°C. The normal hydronic target continues to follow its schedule. Local fan and element checks, boiler pump, flame and domestic hot-water interlocks still apply.

Utility's default fixed room target is 16°C, and Rear Ensuite's is 18°C. Towel rails can heat cool rooms in dated Predbat cheap windows alongside the boiler. Ordinary drying and paid towel boosts yield to a new heating call. Drying remains a separate warm-weather operation, defaults to 30 minutes of eligible heat and expires after 24 hours unserved. A verified binary shower signal can request drying.

On 8 December the owner moved the detached Bosch rear-zone head into the Kitchen and the Kitchen's standalone air sensor into the Utility. The legacy entity IDs remain stable. Kitchen air comes from `sensor.bosch_trv_rear_bedroom_temperature`, Utility air from `sensor.kitchen_temp_sensor_temperature`, and Rear Ensuite air from `sensor.rear_ensuite_sensor_temperature`. The location of the detached head does not restrict which room may request water heat. After the move, each new air source requires a changed temperature sample to avoid accepting an old retained reading.

## Installation and commissioning

Map your local entities and devices using [the binding guide](commissioning/site-bindings.md). Copy the integration directory into HA's `custom_components` directory, validate the HA configuration, and add **Unified Heating** under Devices & services. A newly installed domain normally needs Core to restart for discovery. Apply UI assets using the scripts in `ui/`. Compare burner starts and complete CH flame runs alongside comfort shortfalls, observation coverage, and metered energy.

New installs default to observation. Each positive commissioning result is recorded separately using the admin action `unified_heating.record_commissioning`. Only record a path after its test passes. This action is not exposed to Assist. Component reloads drop in-flight electric jobs. Never change a commissioning gate during a supervised equipment test. Keep the owner informed for live heat tests.

See `commissioning/README.md` for Shelly identities, timer testing, SONOFF and plinth constraints. For an isolated plinth, a protocol implementation in HA cannot replace local fan controls and thermal protection. Never bypass a hardware or expiry gate to make an action succeed.

## Recovery

On a relay fault, stop the device locally, verify it is off and inspect the reported cause. After correcting the fault, an administrator may re-certify that rail. This checks its identity, off state and native protection before rearming. An unexpected Shelly app start on a commissioned rail is stopped and recorded. Local app access is still available while HA is offline; the native timer limits an on command to 60 seconds. Hardware timers protect against communication loss, not a mechanically failed relay.

To withdraw a commissioned path, set its gate false. To roll back the integration, pause, verify owned outputs and overrides have released, then remove its config entry and dashboard. Keep the local element safety limits and manufacturer controls. No action is required on the retired heating archive, extractor, battery controller, or EMS bus.


## Verification

Run `python -m pytest -q tests ui/test_ui.py` with Python 3.12 and pytest, PyYAML and requests installed. Run `node tests/test_kitchen_fan_guard.js` for the local plinth controller simulations. These checks do not energise devices. The [data guide](report/data/README.md) gives the commands to rebuild the figures and report.

## Kitchen fan-only water heating

Home Assistant starts the fan path at 25°C boiler flow when the pump is running, domestic hot water is off and the Kitchen is below target. It can stay on during pump overrun down to 22°C. It uses the boiler flow sensor as an eligibility signal. That reading does not measure the plinth coil or discharge-air temperature.

The local master guard rechecks live pump, hot water and flow data, validates both downstream Shelly identities, confirms the element relay off, and checks fan and master power. It accepts water-only commands. The master and fan renew short hardware timers only on verified operation. Unplugging HA or losing its commands lets the local request expire; the master and fan also have native timers independent of the script. Manual interruption is respected. Local commissioning verified automatic fan operation at 11.1 W and the element off at 0 W, plus an independent timeout and master shutdown. The element remains isolated from HA control.

Install the master script with `commissioning/install_kitchen_fan.py` and publish the retained HA MQTT diagnostic configuration with `commissioning/install_kitchen_fan_diagnostic.py` before recording the water commissioning gate. The diagnostic entity keeps the response topic subscribed so an immediate Shelly reply can reach HA. Check both hardware and HA after restart. The unused element gate stays off. To stop this path permanently, pause heating, withdraw the kitchen water gate, and verify the upstream relay is off.

## Fan recovery and spare-head water requests

A missing power reading during fan spin-up is given time to settle within the existing native relay timers. A temporary read or command failure cuts the upstream output and permits a fresh attempt after a cooldown. Unexpected load, unsafe element feedback and local Off continue to lock the local guard. Home Assistant retries after a minute and clears its prior error only after the guard accepts a new request. The Kitchen fan guard diagnostic now records the last stop reason. An older guard lockout did not preserve its cause.

The owner approved enabling requests through the detached Bosch head after the verified 22:43 boiler call and release and the Rear Ensuite warming during normal morning water circulation. The Kitchen and Front Ensuite can request water heat when below target. The Rear Ensuite keeps the 1°C solo-start threshold and can share existing requests for smaller deficits. Utility stays drying-only. Existing Bosch demand takes precedence. A native Bosch schedule cutoff limits each spare-head request and the integration restores the original programme. Actual emitter delivery on a live standalone automatic call remains to be measured separately, including the Front Ensuite whose pipe probe was unavailable.
