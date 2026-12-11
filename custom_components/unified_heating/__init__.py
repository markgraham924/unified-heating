"""Unified Heating Home Assistant entry point."""
from datetime import timedelta
import asyncio
import logging
from time import time
import voluptuous as vol
from homeassistant.core import SupportsResponse, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.event import async_track_time_interval, async_track_state_change_event
from homeassistant.helpers.service import async_register_admin_service
from .controller import Controller, CH, SLOT, CLIMATE, AIR, PERSON, OUTPUT
from .policy import BOSCH
from .electric import RAILS
DOMAIN="unified_heating"
LOG=logging.getLogger(__name__)
ROOMS=("kitchen",*RAILS)
ACTIONS=("status","pause","resume","start_preheat","cancel_preheat","front_override","cancel_front_override","start_boost","cancel_boost","request_drying","cancel_drying")

async def async_setup_entry(hass,entry):
    c=Controller(hass,entry)
    await c.load()
    from .bosch import recover_proxy_trial
    await recover_proxy_trial(hass,c)
    hass.data.setdefault(DOMAIN,{})[entry.entry_id]=c
    await c.tick()
    await hass.config_entries.async_forward_entry_setups(entry,["sensor"])
    async def handle(call):
        try:
            res=await c.action(call.service,call.data)
            return res if call.return_response else None
        except (ValueError,RuntimeError) as exc:
            raise HomeAssistantError(str(exc)) from exc
    for name in ACTIONS:
        schema={}
        if name in ("start_boost","cancel_boost","request_drying","cancel_drying"):
            schema[vol.Required("room")]=vol.In(RAILS if "drying" in name else ROOMS)
        if name in ("start_boost","request_drying","start_preheat","front_override"):
            schema[vol.Optional("minutes")]=vol.All(vol.Coerce(int),vol.Range(min=1,max=30 if name=="start_boost" else 1440))
        hass.services.async_register(DOMAIN,name,handle,schema=vol.Schema(schema),supports_response=SupportsResponse.OPTIONAL)
    async def commission(call):
        from .bosch import commission_front
        result=await commission_front(hass,c)
        LOG.warning("Unified Heating front commissioning result %s",result)
        return result if call.return_response else None
    # Only HA admins may run live commissioning. Normal operator actions are separately exposable.
    async def admin_commission(call):
        if not call.context.user_id:raise HomeAssistantError("Admin user required")
        user=await hass.auth.async_get_user(call.context.user_id)
        if not user or not user.is_admin:raise HomeAssistantError("Admin user required")
        if call.service=="commission_bosch_idle":
            from .bosch import commission_bosch_idle
            result=await commission_bosch_idle(hass,c,call.data["room"])
            return result if call.return_response else None
        if call.service=="commission_bosch_proxy":
            from .bosch import commission_proxy, isolated_proxy_test
            f=isolated_proxy_test if call.data.get("isolate_front_room") else commission_proxy
            result=await f(hass,c,open_rails_confirmed=call.data["open_rails_confirmed"])
            return result if call.return_response else None
        return await commission(call)
    hass.services.async_register(DOMAIN,"commission_front",admin_commission,schema=vol.Schema({}),supports_response=SupportsResponse.OPTIONAL)
    hass.services.async_register(DOMAIN,"commission_bosch_idle",admin_commission,schema=vol.Schema({vol.Required("room"):vol.In(("dining_room","front_bedroom"))}),supports_response=SupportsResponse.OPTIONAL)
    hass.services.async_register(DOMAIN,"commission_bosch_proxy",admin_commission,schema=vol.Schema({vol.Required("open_rails_confirmed"):bool,vol.Optional("isolate_front_room",default=False):bool}),supports_response=SupportsResponse.OPTIONAL)
    async def certify(call):
        if not call.context.user_id:raise HomeAssistantError("Admin required")
        user=await hass.auth.async_get_user(call.context.user_id)
        if not user or not user.is_admin:raise HomeAssistantError("Admin required")
        gates=dict(c.gates)
        path=call.data["path"]
        if path in ("kitchen_water","kitchen_element") and call.data["verified"]:
            guard=c.kitchen.controller
            verified=await (guard.verify_water_guard() if path=="kitchen_water" else guard.verify_local_guard())
            if not verified:
                raise HomeAssistantError("Local kitchen controller did not verify")
        elif path.endswith("_element") and call.data["verified"]:
            room=path.removesuffix("_element")
            async with c.lock:
                state=await c.rails[room].inspect()
                if state.on or not state.safe_config:raise HomeAssistantError("Rearm requires verified relay off and safe native configuration")
                c.faults.pop(room,None)
                await c.save()
        gates[call.data["path"]]=call.data["verified"]
        data={**entry.data,"commissioned":gates}
        hass.config_entries.async_update_entry(entry,data=data)
    hass.services.async_register(DOMAIN,"record_commissioning",certify,schema=vol.Schema({
        vol.Required("path"):vol.In(("front_room","dining_room","front_bedroom","sonoff","rear_bedroom","open_water_path","kitchen_water","kitchen_element","front_ensuite_water","utility_water",*(r+"_element" for r in RAILS))),
        vol.Required("verified"):bool}))
    showers={c.opts[k+"_shower"]:k for k in RAILS if c.opts.get(k+"_shower","").startswith("binary_sensor.")}
    watched=[*CLIMATE.values(),*AIR.values(),*PERSON,*OUTPUT.values(),CH,SLOT,"predbat.status",
             "predbat.low_rate_start","predbat.low_rate_end",*showers,
             "binary_sensor.boiler_heatingpump","binary_sensor.boiler_tapwateractive","sensor.boiler_curflowtemp",
             *("sensor.bosch_trv_"+k+"_room_status" for k in (*BOSCH,"rear_bedroom"))]
    pending=None
    async def stop_towels():
        c.jobs.central_heating_requested()
        for r,relay in c.rails.items():
            if c.rail_comfort_until.get(r,0)>time() and c.text(SLOT)=="on":
                continue
            if c.g(r+"_element") and (relay.owned or c.text(OUTPUT[r])=="on"):
                try:await relay.stop()
                except Exception as exc:c.faults[r]="Immediate off unconfirmed: "+str(exc)[:120]
    async def run():
        nonlocal pending
        try:
            while getattr(c,"dirty",False) and not c.closed:
                c.dirty=False
                await c.tick()
        except Exception:LOG.exception("Heating decision update failed")
        finally:pending=None
    @callback
    def changed(event):
        nonlocal pending
        if c.closed:return
        if event:
            eid=event.data["entity_id"]
            a,b=event.data["old_state"],event.data["new_state"]
            if eid in showers and a and b and a.state=="off" and b.state=="on":
                c.pending_showers.add(showers[eid])
            if eid in OUTPUT.values() and a and b and a.state=="on" and b.state=="off":
                c.local_off.update(k for k,v in OUTPUT.items() if v==eid)
            if b and (eid==CH and b.state=="on" or eid.endswith("_room_status") and b.state=="heat request"):
                c.veto_epoch+=1
                hass.async_create_task(stop_towels())
        c.dirty=True
        # HA may eagerly finish a task during async_create_task itself.
        if pending is None or pending.done():pending=hass.async_create_task(run())
    entry.async_on_unload(async_track_state_change_event(hass,watched,changed))
    @callback
    def interval(now):
        changed(None)
    entry.async_on_unload(async_track_time_interval(hass,interval,timedelta(seconds=20)))
    entry.async_on_unload(entry.add_update_listener(_reload))
    return True

async def _reload(hass,entry):
    await hass.config_entries.async_reload(entry.entry_id)

async def async_unload_entry(hass,entry):
    c=hass.data[DOMAIN][entry.entry_id]
    async with c.lock:
        c.closed=True
        from datetime import datetime,timezone
        from .bosch import runtime_proxy
        async def stop_proxy():
            if c.g("rear_bedroom"):
                await runtime_proxy(hass,c,demand=False,flow_confirmed=False,now=datetime.now(timezone.utc))
        for shutdown in (lambda:c.bosch.release_all(datetime.now(timezone.utc)),stop_proxy,c.valve.release,c.kitchen.stop):
            try:await shutdown()
            except Exception:LOG.exception("Unable to verify equipment release during unload")
        for relay in c.rails.values():
            if relay.owned:
                try:await relay.stop()
                except Exception:LOG.exception("Relay stop unconfirmed; local expiry remains armed")
    ok=await hass.config_entries.async_unload_platforms(entry,["sensor"])
    if ok:
        for name in (*ACTIONS,"commission_front","commission_bosch_idle","commission_bosch_proxy","record_commissioning"):
            hass.services.async_remove(DOMAIN,name)
        hass.data[DOMAIN].pop(entry.entry_id,None)
    return ok
