# Detached Bosch head trial on 8 December 2026

Times are Europe/London. The owner approved a temporary 15°C Front Room setback. The owner also confirmed a 10-minute boiler anti-cycle delay and pump overrun. The Rear Bedroom Bosch zone refers to the detached head in the Kitchen.

| Time | Observation |
|---|---|
| 14:12:46 | Front Room reported idle with its temporary 15°C target. |
| 14:15:13 | Detached head accepted a 17.5°C override. The other Bosch rooms were idle and hot water was off. The head's window status stayed closed. |
| 14:21:14.986 | EMS reported central heating active and flame on. |
| 14:21:17.921 | Bosch reported the Kitchen head requesting heat, with 65% valve opening. |
| 14:21:19.997 | EMS reported flame off. Central heating became inactive at 14:21:24.993. |
| 14:21:25–14:21:44 | The override cleared, the original Bosch programme and manual 5°C baseline were restored, and the Front Room returned to programme. |

The isolated run shows that the detached head can report demand and is associated with a brief boiler ignition. The pump was already on, so it does not establish ignition. The commissioning service returned an inconclusive result because it did not verify the demand and flame together in one poll. The flame lasted about five seconds, and stopped before the override cleared. The run therefore does not show useful heat delivery or prove that release stopped the flame. The independent Bosch-side timeout was verified again with the 6°C probe. Automated boiler requests from this head remain disabled.

## Rear Ensuite delivery trial

The SONOFF confirmed a 15-minute 22°C temporary request. The spare Bosch head accepted 17.5°C at about 14:35. The three occupied Bosch rooms were idle when the request started. Flame was observed at 14:41 and the measured boiler flow peaked at 40.9°C. The controller observed a Bosch heat request and burner overlap, but the firing period did not reach the 45-second sustained firing criterion. The independent ensuite sensor held at 18.33°C. The SONOFF moved from 17.4°C to 17.5°C during the test, with a later reading of 17.3°C. Those measurements alone do not establish radiator heat delivery.

The test restored the original Bosch programme and manual 5°C mode, removed the 15°C Front Room override, and directly verified the SONOFF back in its 15°C idle baseline with temporary mode disabled. No Bosch proxy automation was enabled. The boiler reported a 32°C requested flow, a 10-minute anti-cycle delay, and a running pump after the burner stopped.

Predbat retained a stale charge command after its 14:30 slot ended. Controller authority was briefly paused to clear the expired command. After a fresh Demand cycle, normal authority was restored and forced dispatch remained zero. Avoid Core restarts when an integration reload applies the change. Batch changes that genuinely need a restart.

## Overnight 19°C trial

The owner opened the Rear Ensuite lockshield by half a turn. The SONOFF acknowledged the 19°C test target with heating demand. The first Bosch staging attempt failed to confirm its idle programme and cleanly restored. The retry passed the native timeout probe, then proved an isolated call and release at 22:43. The head called at 394 seconds and flame was confirmed at 511 seconds. Recorder shows flame from 22:43:34 to 22:43:54. Flow peaked at 38.6°C in pump overrun. The previous Bosch programme and manual 5°C baseline were confirmed restored, the trial journal cleared, and the SONOFF returned to its prior 16°C setting with its temporary timer disabled. HA saved a successful Bosch request/release proof.

The bathroom sensor stayed at 17.30°C and SONOFF local air moved from 16.6°C to 16.5°C. Heat delivery is still unverified after this short firing interval. Seek a normal sustained water-heating run with the valve open before enabling automatic standalone water heat. Whole-home meter baseline 30908.123 kWh was unchanged at the time of the first post-run read. The meter can publish this firing later.

Kitchen fan-only bench test at 22:33 measured fan 11.2 W, upstream 12.6 W, element off at 0 W. Upstream was verified off immediately after. This establishes separate fan operation. Warm-coil delivery and safe timed operation are still open. The owner is unavailable for physical checks overnight and the plinth element is excluded.

## Automatic call verified on 9 December

In the morning, Bosch sometimes returned the previous PG10 schedule just after acknowledging a write. The guard now polls for the accepted programme without resending the write. Home Assistant also discarded valid temperature reports arriving during its own asynchronous evaluation because it measured packet age against the earlier evaluation start. This caused two observed cancellations before burner ignition, with the kitchen temperature briefly shown as missing. The state reader now measures age at the read. An already-started Bosch call tolerates up to 120 seconds of unconfirmed boiler telemetry when the window, other zones and hot-water checks still permit it. The original Bosch-side timeout remains in place.

The corrected automatic Kitchen request started at 08:45:49. Recorder saw the burner at 08:49:58–08:50:36, with occupied Bosch rooms idle and hot water off. The spare-head status later reported a heat request. The kitchen plinth master was on from 08:50:46 to 08:51:47. Kitchen air stayed near 16°C. At 08:59:47 the controller released the request at its scheduled cutoff, verified restoration through the Bosch gateway, and removed its recovery journal. Predbat completed a fresh Demand cycle at 08:52:44. No boiler parameters or electric element settings were changed.
