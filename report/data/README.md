# Field-study data

These files describe the October–December 2026 experiments in [the report](../unified-heating.pdf). [The experiment register](experiment-register.md) identifies the observations available only in historical summaries. [Commissioning receipts](../../commissioning/) provide dated evidence for the controller, rather than assuming that a successful command caused physical heating.

| CSV | Origin and scope |
| --- | --- |
| historical_gas | Four published whole-home increments transcribed from the 30 October–2 November 72-hour review. Partial-day intervals are marked with their hours. |
| automatic_proxy | 82 Recorder and controller polls on 9 December. Burner observation, flow, air and the temporary override are separate series. |
| initial_ensuite_delivery | 104 polls from the 8 December trial with a confirmed SONOFF valve timer. Gaps during installation recovery are preserved. |
| combined_room_call | 74 controller and Recorder polls from the 9 December combined Kitchen and Rear Ensuite request. |
| plinth_load | 290 EMS polls from a short 9 December thermostat/load observation. The file ends with the burner active. |
| dining_fan | 605 EMS, relay and room-sensor polls on 9 December. This includes a transition from the common spare-head request to a Dining radiator call. Relay watts are direct observed power. |
| ensuite | 814 polls on 9 December during the 20°C trial after the lockshield was opened further. The independent air reading was carried forward between reports. |
| towel_relays | Direct transcription of the three supervised missing-renewal experiments preserved in the commissioning receipts. |
| boost_readbacks | One direct Kitchen Shelly sample from the 10 December dashboard boost and one measured Utility peak from the 8 December paid boost. These are instantaneous power or peak observations. |

Blank cells indicate missing or unavailable observations. Names ending in `_c`, `_s`, `_w`, `_pct`, and `_kwh` use degrees Celsius, seconds, watts, percent, and kWh respectively. Boolean telemetry uses 1 for on and 0 for off. Polls are irregular and thermometer state can be repeated without a new physical sample. For complete sampled runs, the flame duration is the difference between the first on and next off poll. Recorder transition timestamps are preferred where the experiment receipt records them. Gas values describe the whole-home meter's published increments, including potential DHW, and can be delayed. They cannot be assigned to one emitter. In the Dining file, the initial cumulative index was subtracted. No location or resident event history appears in the data.

To rebuild the vector figures, run `python report/make_figures.py` from the repository root with Matplotlib installed. Run `latexmk -pdf unified-heating.tex` from `report/` to compile the paper.
