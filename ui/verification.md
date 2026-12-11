# Interface verification, 8 December 2026

During observation-mode commissioning the CLI issued `unified_heating.status` over HA REST and received seven room records. The HA script wrapper returned the same mode. The native Assist MCP endpoint listed all eleven named controls, and invoking its status tool returned household, room and commissioning data. The connected ChatGPT Home Assistant plugin also returned that data through Nabu Casa by calling `script.unified_heating_status` via its generic action tool. The active chat's cached tool list did not yet include the individually named new scripts. There was no independent on-device Dot test. These checks did not request heat.

The three-view dashboard read back exactly as installed, and HA rendered its Markdown templates. All thirteen numeric tracking entities loaded. After the sensor move, the dashboard rendered Kitchen and Utility with their actual HA source IDs and verified fresh readings. The CLI, wrapper, and native MCP status were rechecked after commissioned paths changed the mode to active. A completed burner-run length is unknown until the system observes a full central-heating flame segment. Front Ensuite reports relay feedback; measured energy is shown only for Rear Ensuite and Utility.

Six identified raw Shelly outputs and the two legacy towel switches are excluded from Assist conversation. The Utility raw switch is also excluded from Alexa. The other assistant and household entities retain their previous exposure.

To recheck the read-only command path, set the CLI environment and run `python ui/check_status.py`. To verify package and control structure offline, run `python ui/test_ui.py`.
