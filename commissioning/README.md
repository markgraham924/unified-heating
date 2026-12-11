# Electric heating commissioning

This record preserves the 8 December baseline and early trials. Later verification commissioned both guarded plinth delivery paths. See the [field report](../report/unified-heating.pdf) for the later fan-only and electric results, and the [binding guide](site-bindings.md) for adapting example device mappings.

## Verified on 8 December 2026

All three physical towel relays were off before and after setting their native auto-off delay to 60 seconds. All reboot to Off, with detached switch inputs. Front is a Shelly 1 Mini Gen3 and reports relay state only. Rear is a 1PM Mini Gen3 and Utility is a Plus 1PM Mini. Both metered rails read 0 W. The previous native timers were eight hours on Front, ten hours on Rear and disabled on Utility. Manual operation via the Shelly app now times out after one minute as well.

No enabled on-schedules, installed scripts or enabled webhooks were found on these three units. The existing front/utility Off schedules and rear firmware schedule were preserved. The signed-in Shelly Cloud house showed no scenes and no thermostats. Other home devices and extractor controls were unchanged.

Run `python towel_shelly.py` for a read-only repeat audit. Use `--set-safe-timers` only for the allowlisted devices. This operation checks identity and requires the output already off.

## Supervised dropout test

Use `python verify_towel.py --room ROOM --supervised` with HA_URL and HA_TOKEN supplied from the operator's existing authentication context. Room keys are front_ensuite, rear_ensuite and utility. Test one at a time while on site, with no active heat request or unrelated work underway. Be ready to use physical Off. Do not test during an HA restart. The tool starts a nine-second lease, extends it four seconds later for fourteen seconds, sends no further on commands, and checks that the relay stops locally and stays off. Both metered rails must report a real load during the run and zero after. A heating demand, failed readback, or unexpected timing aborts and requests Off. Onboard timers alone do not prove the supervised test passed.

verify_reboot.py checks actual off-load firmware restarts with automation disabled. Each relay must already be off with native protection configured. It rechecks identity, output, measured power where available, the new device uptime, and timer configuration. The successful 8 December results are in towel-reboot-2026-12-08.jsonl. No abrupt mains cut under load was performed.

## Kitchen and Rear Ensuite

There is no commissioned combined kitchen controller. Keep the plinth isolated. The integration does not ever control bare fan or element relays.

Rear Ensuite uses the SONOFF TRV-ZBT with a bounded local timer through the existing Zigbee2MQTT connection. Its three optional HA entities remain disabled to avoid reloading the whole MQTT integration. The single-device adapter can issue a non-retained native timer and read back the timer mode and target. The baseline is measured independently of the temporary setpoint. A timer can be tested by applying the existing ordinary target for one minute with the room comfortably warmer, confirming idle and verifying the ordinary setpoint after natural expiry. This does not establish valve movement, water flow, or detached-head boiler control.
## Optional combined kitchen controller

An independently commissioned local controller can implement the documented MQTT contract at `unified_heating/kitchen_guard/v1`. No compatible receiver is installed on 8 December. Nothing here restores the retired scripts. The protocol requires a dedicated MQTT identity with broker permissions limited to this device path. Local safety and expiry must continue working without MQTT or HA.

Requests on `/request` and acknowledgements on `/response` are JSON messages sent with QoS 0 and retain false. Each contains `v=1`, a request ID, operation, and the master, fan and element identifiers from the device mapping in kitchen.py. The receiver must discard expired commands using `command_expires_utc`, reject unsynchronised time, and never grant a repeated ID more time. It must publish a fresh correlated response only after physical readback. Check both hot/cold pipe inputs and actual fan permissives locally for each start. The separate local supervisor cuts power if the controller fails.

* `health` reports commissioning, independent guard, watchdog, validated fan/pipe sensor channels, available fan overrun, an enforced local maximum of 60 seconds or less, and no latched fault.
* `request` specifies water/electric, temperature, and a lease of 1 to 60 seconds. The response echoes the granted mode/target, remaining seconds, local permission and fault state. Invalid or missing acknowledgement prevents renewal.
* `stop` cancels the lease and confirms element output off with no more than 3 W measured element residual. Fan overrun is handled locally and may still be active.

The matching option is `kitchen_guard_topic`. A matching name or successful MQTT handshake alone does not commission hardware. Leave both kitchen modes disabled until independent physical cutoff, adequate airflow, safe overrun, local expiry and fault isolation have been demonstrated on site.
Observed 8 December on the physical Rear Ensuite valve. The ordinary target was 15°C, heat mode, idle, and air was 18.3°C. The TRV reported a one-minute 15°C native timer. At 66.2 seconds it reported timer disabled without an HA release command. It remained idle at its original operating setpoint with no fault. The previous timer-editor values (five minutes, 30°C) were restored while the timer was disabled. The kitchen master was independently verified off at 0 W with no local controller scripts installed.
The three short outage tests passed on 8 December. Local Off after renewal was observed at 14.24 seconds for Front, 14.09 seconds for Rear (615.9 W to 0 W), and 15.86 seconds for Utility (312.8 W to 0 W). No unexpected restart was seen in the post-stop observation window. The first Front attempt cancelled on HA telemetry timeout and verified Off. The successful retry used persistent telemetry polling. This is a test of missing renewals, not an actual house-wide outage or hardware reboot.

After the gates were enabled, the real HA action unified_heating.start_boost for Utility (requested duration one minute, outside a Predbat cheap slot) refused to start while Front Room reported a heat request. The service returned “Central heating is requested or its state is unknown.” Direct Shelly readback remained Off at 0 W. This exercises the command path's demand veto, including periods when the boiler is between firing cycles.
A later genuine idle window allowed the positive end-to-end paid test to pass. With the Predbat cheap slot off, unified_heating.start_boost accepted a one-minute Utility request. The relay switched on and the meter registered 238.3 W during the brief test. unified_heating.cancel_boost then switched it off, the meter fell to 0 W, and the HA boost and requested-output fields cleared. The durable receipt is utility-paid-2026-12-08.json.
## Boiler telemetry

The read-only EMS adapter calls only the system-info and boiler HTTP GET endpoints on the house gateway. A typed result needs both recently advancing HT3 traffic and a changed value from this specific Worcester boiler. Startup, disconnected bus, gateway reboot, a frozen boiler source, an ambiguous firing state, or a failed read produces unknown. Other rooms' demand and the boiler's own CH/flame/DHW state remain separate. The live smoke reached its first confirmed idle observation 52.6 seconds after starting, with the gateway's bus writes unchanged at zero. Run verify_ems.py for a repeat read-only smoke check. An entirely static boiler can still yield unknown; the adapter never treats a successful HTTP response alone as proof of current boiler data.
