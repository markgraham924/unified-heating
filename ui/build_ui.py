"""Build the HA script package and standalone Lovelace dashboard from one action catalogue."""
from pathlib import Path
import yaml
HERE=Path(__file__).resolve().parent
ALL=["kitchen","front_ensuite","rear_ensuite","utility"]
LABEL={"kitchen":"Kitchen","front_ensuite":"Front Ensuite","rear_ensuite":"Rear Ensuite","utility":"Utility"}
CAT={
"status":("Heating status","Explain household mode, room demand, electricity use and blocked requests."),
"pause":("Pause unified heating","Pause Home Assistant heating coordination and release owned requests."),
"resume":("Resume unified heating","Resume coordination within the current commissioning limits."),
"start_preheat":("Start home preheat","Temporarily lift the away cap. Defaults to 60 minutes. Does not bypass equipment protection."),
"cancel_preheat":("Cancel home preheat","Cancel the current preheat and re-evaluate the away cap."),
"start_boost":("Start electric heating boost","Request a timed electric boost, even at a higher tariff. The Kitchen boost raises its electric heating target by up to 3 °C. Central heating blocks towel boosts."),
"cancel_boost":("Cancel electric heating boost","Cancel the electric boost in a named room."),
"request_drying":("Request towel drying","Queue towel drying on a named rail for eligible cheap electricity. Central heating clears the request."),
"cancel_drying":("Cancel towel drying","Clear a named rail's drying job."),
"front_override":("Override Front Room setback","Temporarily allow a small solo Front Room heat request."),
"cancel_front_override":("Cancel Front Room override","Release the timed Front Room setback override.")}
def make_scripts():
    scripts={}
    for key,(title,desc) in CAT.items():
        f={}
        if key in ["start_boost","cancel_boost","request_drying","cancel_drying"]:
            options=ALL if "boost" in key else ALL[1:]
            f["room"]={"name":"Room","description":"Choose the room to control.","required":True,"selector":{"select":{"options":[{"value":v,"label":LABEL[v]} for v in options]}}}
        if key in ["start_boost","start_preheat","front_override","request_drying"]:
            f["minutes"]={"name":"Minutes","description":"Optional duration. Leave empty for the configured default.","required":False,"selector":{"number":{"min":1,"max":30 if key=="start_boost" else 1440,"mode":"box","unit_of_measurement":"min"}}}
        action={"action":"unified_heating."+key}
        if f:
            items=["{'room': room}" if "room" in f else "{}"]
            if "minutes" in f: items+=["({'minutes': minutes | int} if minutes is defined and minutes is not none else {})"]
            action["data"]= "{{ "+items[0]+(" | combine("+items[1]+")" if len(items)>1 else "")+" }}"
        action["response_variable"]="report"
        seq=[action,{"stop":"Heating status" if key=="status" else "Heating request processed","response_variable":"report"}]
        scripts["unified_heating_"+key]={"alias":title,"description":desc,"mode":"parallel","max":4,**({"fields":f} if f else {}),"sequence":seq}
    return {"script":scripts}
def btn(key,title,room=None,confirmation=False):
    a={"action":"perform-action","perform_action":"script.unified_heating_"+key}
    if room:a["data"]={"room":room}
    if confirmation:a["confirmation"]={"text":f"{title}? A paid boost can use electricity outside a cheap slot." if key=="start_boost" else title+"?"}
    return {"type":"button","name":title,"icon":"mdi:"+({"start_boost":"lightning-bolt","cancel_boost":"lightning-bolt-outline","request_drying":"radiator","cancel_drying":"radiator-off","start_preheat":"home-thermometer","pause":"pause","resume":"play"}.get(key,"timer-outline")),"tap_action":a,"show_state":False}
def grid(cards,columns=2):return {"type":"grid","columns":columns,"square":False,"cards":cards}
def make_dashboard():
    e="sensor.unified_heating_status"
    def md(title,content):return {"type":"markdown","title":title,"content":content}
    overview=md("Heating now","""{% set e = 'sensor.unified_heating_status' %}
{% macro yn(v) %}{{ 'Yes' if v is sameas true else 'No' if v is sameas false else 'Unknown' }}{% endmacro %}
{% macro until(v) %}{{ as_local(as_datetime(v)).strftime('%H:%M') if as_datetime(v,none) else 'Inactive' }}{% endmacro %}
**Controller** {{ states(e) | replace('_',' ') | title }} · **Household** {{ (state_attr(e,'household') or 'Unknown') | title }}

**Water heat requested** {{ yn(state_attr(e,'central_heating_demand')) }} · **Boiler CH active** {{ yn(state_attr(e,'ch_active')) }}
**Eligible cheap slot** {{ yn(state_attr(e,'cheap_slot')) }}{% if not state_attr(e,'tariff_fresh') %} · No fresh tariff confirmation{% endif %}

**Preheat until** {{ until(state_attr(e,'preheat_until')) }} · **Front Room override until** {{ until(state_attr(e,'front_override_until')) }}

{{ state_attr(e,'last_decision') or 'Waiting for the heating controller.' }}
{% set faults = state_attr(e,'faults') or {} %}{% for k,v in faults.items() %}
**Attention · {{ k | replace('_',' ') | title }}** {{ v }}
{% endfor %}""")
    rooms=md("Room decisions","""{% set rooms = state_attr('sensor.unified_heating_status','rooms') or {} %}
| Room | Air °C | Schedule °C | Target °C | Decision |
|---|---:|---:|---:|---|
{% for k,r in rooms.items() %}| {{ k | replace('_',' ') | title }} | {{ r.get('temperature') if r.get('temperature') is not none else '—' }} | {{ r.get('scheduled') if r.get('scheduled') is not none else '—' }} | {{ r.get('target') if r.get('target') is not none else '—' }} | {{ r.get('reason','—') }} |
{% endfor %}""")
    electric=md("Electric requests","""{% set loads = state_attr('sensor.unified_heating_status','electric') or {} %}
{% for k,r in loads.items() %}**{{ k | replace('_',' ') | title }}** · {{ r.get('reason','—') }}
Boost until {{ r.get('boost_until') or '—' }}{% if r.get('boost_target') is not none %} · Boost target {{ r.get('boost_target') }} °C{% endif %} · Drying until {{ r.get('drying_until') or '—' }}

{% endfor %}""")
    v=[overview,grid([btn("start_preheat","Preheat home"),btn("cancel_preheat","Cancel preheat"),btn("front_override","Override Front Room"),btn("cancel_front_override","End room override")]),rooms,grid([btn("pause","Pause control",confirmation=True),btn("resume","Resume control",confirmation=True)]),{"type":"history-graph","title":"Control and tariff history","hours_to_show":24,"entities":[e,"binary_sensor.predbat_low_rate_slot"]}]
    loads=[electric,md("Before starting a boost","A boost may use paid electricity outside a cheap slot. The Kitchen boost raises its electric heating target by up to 3 °C. Central heating blocks towel boosts.")]
    for room in ALL:
        r=LABEL[room]
        buttons=[btn("start_boost","Boost "+r,room,True),btn("cancel_boost","Cancel boost",room)]
        if room!="kitchen": buttons.extend([btn("request_drying","Request drying",room),btn("cancel_drying","Cancel drying",room)])
        loads.extend([{"type":"heading","heading":r},grid(buttons)])
    details=[{"type":"entities","title":"Controller and source signals","entities":[e,"binary_sensor.predbat_low_rate_slot"]},md("Commissioning","""{% set m=state_attr('sensor.unified_heating_status','commissioning') or {} %}
{% if not m %}Controller status unavailable.
{% else %}
**Rear Ensuite water heat** · {{ 'Enabled. The spare Bosch head can request heat.' if m.rear_bedroom and m.open_water_path and m.sonoff else 'Pending. Prove that a spare-head call sends hot water through the radiator.' }}

**Front Ensuite water heat** · {{ 'Enabled.' if m.front_ensuite_water and m.rear_bedroom and m.open_water_path else 'Standalone calls depend on the spare-head test. The rail can warm during existing water circulation.' }}

{% set head=state_attr('sensor.unified_heating_status','spare_head_last_event') %}
{% if head %}**Spare Bosch head** · {{ head.event | title }} ({{ head.reason | replace('_',' ') }}) at {{ as_local(as_datetime(head.time)).strftime('%H:%M') }}.
{% endif %}

**Kitchen plinth** · {% if m.kitchen_water %}Fan-only water heat enabled. Starts at 25°C boiler flow and stops below 22°C, including during pump overrun when the kitchen needs heat.{% else %}Fan-only water heat held for commissioning.{% endif %} Electric element {{ 'enabled' if m.kitchen_element else 'isolated' }}.

**Utility** · Drying only by default. No standalone water-heat request.

**Bosch room setbacks** · {{ 'Enabled in Dining Room, Front Room and Front Bedroom.' if m.dining_room and m.front_room and m.front_bedroom else 'Some occupied-room controls are held.' }}

**Rear Ensuite SONOFF** · {{ 'Timed valve control enabled.' if m.sonoff else 'Timed valve control held.' }}

**Electric towel rails** · {% set enabled=[('Front Ensuite',m.front_ensuite_element),('Rear Ensuite',m.rear_ensuite_element),('Utility',m.utility_element)] %}{% for label,ready in enabled %}{{ label }} {{ 'enabled' if ready else 'held' }}{{ ', ' if not loop.last else '.' }}{% endfor %}
{% endif %}"""),{"type":"entities","title":"Actions with custom duration","entities":[{"entity":"script.unified_heating_"+key,"tap_action":{"action":"more-info"}} for key in ["start_boost","request_drying","start_preheat","front_override"]]}]
    loads.insert(1,md("Boost cost at the current rate","""{% set e='sensor.cutover_supplier_import_price' %}{% set p=states(e) | float(none) %}
{% set start=as_timestamp(state_attr(e,'valid_from'),none) %}{% set end=as_timestamp(state_attr(e,'valid_to'),none) %}{% set t=as_timestamp(now()) %}
{% if p is not none and state_attr(e,'unit_of_measurement')=='p/kWh' and start is not none and end is not none and start<=t<end %}
Current import **{{ p | round(2) }} p/kWh**. These 30-minute estimates assume continuous heat and an unchanged tariff.

| Element | Reference load | 30 minutes |
|---|---:|---:|
| Kitchen (when commissioned) | 1.2 kW limit | {{ (p*1.2*0.5) | round(1) }}p |
| Rear Ensuite | 616 W measured | {{ (p*0.616*0.5) | round(1) }}p |
| Utility | 313 W measured | {{ (p*0.313*0.5) | round(1) }}p |
| Front Ensuite | unconfirmed | unknown |

A 10-minute boost uses one third of the amount shown. Thermostat cycling can reduce usage.
{% else %}No current dated price is available. Boost cost is unknown.{% endif %}"""))
    details.insert(0,md("Room temperature sources","""{% set rooms=state_attr('sensor.unified_heating_status','rooms') or {} %}
| Room | HA source | Source check |
|---|---|---|
{% for key,r in rooms.items() %}{% set src=r.get('temperature_source') %}{% set ok=r.get('temperature_source_verified',r.get('temperature_location_verified')) %}| {{ key | replace('_',' ') | title }} | {{ ('`' ~ src ~ '`') if src else 'Unassigned' }} | {{ 'Verified reading' if ok is sameas true else 'Awaiting verified reading' if ok is sameas false else 'Unreported' }} |
{% endfor %}
The detached Bosch head is now in the Kitchen, and the standalone probe is in Utility. Both moves are owner-confirmed. Their original HA IDs are retained."""))
    details[:0]=[{"type":"entities","title":"Relay feedback and metered electricity","entities":["binary_sensor.front_ensuite_towel_rail_output","binary_sensor.rear_ensuite_towel_rail_output","sensor.rear_ensuite_radiator_power","sensor.rear_ensuite_radiator_energy","binary_sensor.utility_towel_rail_output","sensor.shelly1pmmini_020000000003_switch_0_power","sensor.shelly1pmmini_020000000003_switch_0_energy","binary_sensor.kitchen_plinth_supply_output"]},{"type":"history-graph","title":"Heating, burner and domestic hot water","hours_to_show":24,"entities":["binary_sensor.boiler_heatingactive","binary_sensor.boiler_burngas","binary_sensor.boiler_tapwateractive"]}]
    details += [{"type":"entities","title":"Observed heating performance","entities":["sensor.unified_heating_ch_starts_observed_today","sensor.unified_heating_last_completed_ch_flame_run","sensor.unified_heating_ch_flame_minutes_today","sensor.unified_heating_ch_monitoring_minutes_today","sensor.unified_heating_rear_ensuite_metered_energy_today","sensor.unified_heating_utility_metered_energy_today"]},{"type":"history-graph","title":"Minutes below effective target today","hours_to_show":24,"entities":["sensor.unified_heating_"+r+"_minutes_below_target_today" for r in ["front_room","dining_room","front_bedroom","kitchen","front_ensuite","rear_ensuite","utility"]]}]
    return {"title":"Unified Heating","views":[{"title":title,"path":path,"icon":icon,"cards":cards} for title,path,icon,cards in [("Overview","overview","mdi:home-thermometer",v),("Electric and drying","electric","mdi:lightning-bolt",loads),("Diagnostics","diagnostics","mdi:chart-line",details)]]}
if __name__=="__main__":
    for fn,x in [("package.yaml",make_scripts()),("dashboard.yaml",make_dashboard())]:
        (HERE/fn).write_text(yaml.safe_dump(x,sort_keys=False,allow_unicode=True,width=200),encoding="utf-8")
