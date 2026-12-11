"""Bosch clock overrides for the four commissioned RRC2 zones.

Never writes the standalone manual setpoint, operating mode, or the boiler bus.
All times are aware datetimes. Call expire() on startup and on each policy tick.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta, timezone
import math

ZONES = {
    "dining_room": ("climate.living_room_heating", "zn1"),
    "front_room": ("climate.front_lounge_heating", "zn2"),
    "front_bedroom": ("climate.front_bedroom_heating", "zn3"),
    "rear_bedroom": ("climate.rear_bedroom_heating", "zn4"),
}
PROXY = "rear_bedroom"
PROXY_LIMIT = timedelta(minutes=15)
PROXY_TELEMETRY_GRACE = 120
LOG = logging.getLogger(__name__)


def finite_temperature(value):
    return (isinstance(value, (float, int)) and not isinstance(value, bool)
            and math.isfinite(value) and 0 <= value <= 45)


def allow_room_call(actual, target, *, solo_limited=False, already_admitted=False,
                    other_water=False, override=False):
    """other_water means independent accepted demand, excluding this room."""
    if not finite_temperature(actual) or not finite_temperature(target):
        return False
    deficit = round(target - actual, 6)
    return deficit > 0 and (not solo_limited or deficit >= 1 or
                            already_admitted or other_water or override)


def _aware(v):
    return isinstance(v, datetime) and v.utcoffset() is not None


class BoschAdapter:
    """Serialized, verifiable, persistently owned clock overrides."""

    def __init__(self, hass, *, enabled_zones=(), proxy_commissioned=False):
        self.hass = hass
        self.enabled_zones = frozenset(enabled_zones)
        self.proxy_commissioned = proxy_commissioned
        self._lock = asyncio.Lock()
        self._storage_lock = asyncio.Lock()
        self._data = None
        self._store = None

    async def native_schedules(self, now):
        """Read EasyControl programmes independently of each zone's effective target.

        Fetch programmes in use and resolve prior-week carryover in local wall
        time. A failed lookup yields None for the affected zone. Never substitute
        the thermostat target because RRC2 echoes an owned override there.
        """
        from zoneinfo import ZoneInfo
        if not hasattr(self,"_schedule_lock"):
            self._schedule_lock=asyncio.Lock()
            self._pg_assign={}
            self._pg_weeks={}
            self.native_switches={}
            self._baseline_samples={}
            self._checked_native={}
        zones=tuple(k for k in ZONES if k!=PROXY)
        local=now.astimezone(ZoneInfo(self.hass.config.time_zone))
        ts=now.timestamp()
        async with self._schedule_lock:
            await self._load()
            async def assignment(room):
                st=self.hass.states.get(ZONES[room][0])
                if not st or st.state!="auto":
                    self._pg_assign.pop(room,None)
                    return None
                cached=self._pg_assign.get(room)
                if cached and ts<cached[0]:return cached[1]
                try:
                    ep=self._endpoint(room)
                    node=await self._node(ep,"clockProgram")
                    val=node["value"]
                    if (str(node.get("used","")).lower()!="true" or isinstance(val,bool)
                            or not isinstance(val,(int,float)) or not float(val).is_integer()
                            or not 1<=val<=24):raise ValueError("No active Bosch programme")
                    found=(ep, int(val))
                except Exception:
                    found=None
                self._pg_assign[room]=(ts+(120 if found else 30),found)
                return found

            assignments=await asyncio.gather(*(assignment(r) for r in zones))
            distinct={}
            for item in assignments:
                if item:
                    ep,pid=item
                    distinct[(ep[1],pid)]=ep
            async def week(key,ep):
                cached=self._pg_weeks.get(key)
                if cached and ts<cached[0]:return cached[1]
                try:
                    co,gw,_=ep
                    path=f"/programs/pg{key[1]}/week"
                    node=await co.bhc.async_action_universal_get(gw,"/resource"+path)
                    if not isinstance(node,dict) or node.get("id")!=path or node.get("type")!="weekProgram":
                        raise ValueError("Invalid week programme")
                    result=_programme_point(node["value"],local)
                except Exception:
                    result=None
                ttl=(min(ts+300,result[1].timestamp()) if result else ts+30)
                self._pg_weeks[key]=(ttl,result)
                return result

            pairs=await asyncio.gather(*(week(k,ep) for k,ep in distinct.items()))
            resolved=dict(zip(distinct,pairs))
            out={}
            for room,item in zip(zones,assignments):
                point=resolved.get((item[0][1],item[1])) if item else None
                # A zone-specific native target can differ during optimum start.
                # While no override exists, accept the manufacturer's fresh zone
                # value. While owned, recover the pre-write value from storage
                # within that same programme segment only. Never use command
                # echoes to feed back into the policy's next target.
                actual_target=point[0] if point else None
                if point:
                    st=self.hass.states.get(ZONES[room][0])
                    attrs=getattr(st,"attributes",{})
                    segment=(item[1],point[0],point[1].timestamp())
                    owned=self._data.get(room)
                    sample=self._baseline_samples.get(room)
                    if owned and not owned.get("yielded"):
                        if (owned.get("programme")==item[1] and ts<owned.get("native",0) and
                                owned.get("week_target")==point[0] and finite_temperature(owned.get("baseline"))):
                            actual_target=owned["baseline"]
                        # A programme edit or new switch immediately invalidates
                        # the old snapshot and the independent programme wins.
                    elif attrs.get("clock_override_active") is False:
                        raw=attrs.get("scheduled_temperature")
                        try:age=ts-st.last_reported.timestamp()
                        except (AttributeError,TypeError,ValueError):age=3600
                        # Ignore lagged reports from a previous programme segment.
                        if 0<=age<=300 and finite_temperature(raw) and raw>=5:
                            reported=st.last_reported.astimezone(local.tzinfo)
                            if reported>=point[2]:
                                if raw==point[0]:
                                    self._baseline_samples[room]=(segment,raw,ts)
                                else:
                                    check=self._checked_native.get(room)
                                    if not check or check[0]!=segment or ts>=check[2]:
                                        try:
                                            direct,cap=await asyncio.gather(
                                                self._node(item[0],"temperatureHeatingSetpoint"),
                                                self._override(item[0]))
                                            valid=(direct["value"]==raw and cap["value"]==0)
                                        except Exception:valid=False
                                        check=(segment,raw if valid else None,ts+60)
                                        self._checked_native[room]=check
                                    if check[1] is not None:
                                        actual_target=check[1]
                                        self._baseline_samples[room]=(segment,actual_target,ts)
                    elif sample and sample[0]==segment and ts-sample[2]<=300:
                        actual_target=sample[1]
                out[room]=actual_target
                self.native_switches[room]=point[1] if point else None
                if point and room in self._pg_assign:
                    deadline,assignment_value=self._pg_assign[room]
                    self._pg_assign[room]=(min(deadline,point[1].timestamp()),assignment_value)
            return out

    async def _load(self):
        if self._data is not None:return
        async with self._storage_lock:
            if self._data is None:
                from homeassistant.helpers.storage import Store
                self._store = Store(self.hass, 1, "unified_heating.bosch_ownership")
                self._data = await self._store.async_load() or {}

    async def _save(self):
        await self._store.async_save(self._data)

    def _endpoint(self, room):
        from homeassistant.helpers import entity_registry as er
        entity, field = ZONES[room]
        rec = er.async_get(self.hass).async_get(entity)
        if not rec or rec.platform != "bosch_homecom" or not rec.config_entry_id:
            raise ValueError("Bosch zone registration unavailable")
        entry = self.hass.config_entries.async_get_entry(rec.config_entry_id)
        for co in (getattr(entry, "runtime_data", None) or []):
            if (f"{co.unique_id}-{field}" == rec.unique_id and
                    type(co).__name__ == "BoschComModuleCoordinatorRrc2"):
                return co, str(co.unique_id), field
        raise ValueError("Bosch RRC2 gateway unavailable")

    async def _node(self, endpoint, leaf):
        co, gateway, field = endpoint
        path = f"/zones/{field}/{leaf}"
        node = await co.bhc.async_action_universal_get(gateway, "/resource" + path)
        if not isinstance(node, dict) or node.get("id") != path or "value" not in node:
            raise ValueError("Bosch resource readback unavailable: " + leaf)
        return node

    async def _override(self, ep):
        n = await self._node(ep, "clockOverride/temperatureHeating")
        if (n.get("writeable") != 1 or n.get("minValue") != 0 or
                n.get("unitOfMeasure") != "C" or not finite_temperature(n["value"])):
            raise ValueError("Bosch clock override metadata changed")
        return n

    async def _write(self, ep, value):
        co, gateway, field = ep
        await co.bhc.async_set_zone_clock_override_temp_heating(gateway, field, value)
        # No repeat writes on a delayed cloud echo. Keep the ownership record
        # across an uncertain result so expiry can inspect the actual setting.
        for delay in (0, 1, 2):
            if delay:
                await asyncio.sleep(delay)
            if (await self._override(ep))["value"] == value:
                await co.async_request_refresh()
                return
        raise ValueError("Bosch did not confirm clock override")

    async def set_target(self, room, value, *, now, expires_at, native_expiry,
                         flow_confirmed=False):
        """Return applied/unchanged or the concrete reason a write was withheld."""
        if room not in ZONES or room not in self.enabled_zones:
            return "zone_not_commissioned"
        if not all(_aware(v) for v in (now, expires_at, native_expiry)):
            return "missing_expiry"
        if not now < expires_at or not now < native_expiry <= now + timedelta(days=1):
            return "invalid_expiry"
        if not finite_temperature(value) or not 5 <= value <= 30:
            return "invalid_target"
        if room == PROXY:
            if not self.proxy_commissioned or flow_confirmed is not True:
                return "proxy_flow_unconfirmed"
            # Without HA, the actual programmed switch must end this request.
            if native_expiry > min(now + PROXY_LIMIT, expires_at):
                return "proxy_native_timeout_unproven"
        async with self._lock:
            await self._load()
            record = self._data.get(room)
            if record and now.timestamp() >= record["native"]:
                del self._data[room]
                await self._save()
                record = None
            if record and record.get("yielded"):
                return "operator_override"
            ep = self._endpoint(room)
            if (await self._node(ep, "userMode"))["value"] != "clock":
                return "manufacturer_manual_mode"
            st = self.hass.states.get(ZONES[room][0])
            if not st or st.state != "auto":
                return "manufacturer_not_auto"
            if room == PROXY:
                native = (await self._node(ep, "temperatureHeatingSetpoint"))["value"]
                nxt, remaining = await asyncio.gather(self._node(ep,"nextSetpoint"),
                                                     self._node(ep,"timeToNextSetpoint"))
                minutes = remaining["value"]
                # The gateway publishes integer minutes. Allow one minute for
                # rounding when bounding actual device-side expiry.
                if (nxt["value"] != 5 or remaining.get("unitOfMeasure") != "mins" or
                        not isinstance(minutes,(int,float)) or isinstance(minutes,bool) or
                        not math.isfinite(minutes) or minutes < 0 or
                        timedelta(minutes=minutes+1)>min(PROXY_LIMIT,expires_at-now)):
                    return "proxy_next_baseline_unproven"
                if native != 5:
                    return "proxy_baseline_not_idle"
            cap = await self._override(ep)
            if (value > cap.get("maxValue", 0) or
                    cap.get("stepSize") != 0.5 or not float(value * 2).is_integer()):
                return "unsupported_target"
            before = cap["value"]
            if record and before != record["value"]:
                record["yielded"] = True
                await self._save()
                return "operator_override"
            if not record and before != 0:
                return "operator_override"
            expiry = min(expires_at, native_expiry).timestamp()
            if record and before == value:
                if record["expires"] != expiry:
                    record["expires"] = expiry
                    await self._save()
                return "unchanged"
            if record:
                base={k:record[k] for k in ("baseline","programme","week_target") if k in record}
            else:
                n,pg=await asyncio.gather(self._node(ep,"temperatureHeatingSetpoint"),
                                          self._node(ep,"clockProgram"))
                raw=n["value"]
                pid=pg["value"]
                if not finite_temperature(raw) or raw<5 or not isinstance(pid,(float,int)) or not 1<=pid<=24:
                    return "unverified_native_baseline"
                cache=getattr(self,"_pg_weeks",{}).get((ep[1],int(pid)))
                base=dict(baseline=raw,programme=int(pid),
                          week_target=cache[1][0] if cache and cache[1] else raw)
            self._data[room] = {**base,"value": value, "expires": expiry,
                                "native": native_expiry.timestamp()}
            await self._save()
            await self._write(ep, value)
            return "applied"

    async def release(self, room, *, now):
        async with self._lock:
            await self._load()
            record = self._data.get(room)
            if not record:
                return "not_owned"
            if record.get("yielded"):
                if now.timestamp() >= record["native"]:
                    del self._data[room]
                    await self._save()
                return "operator_override"
            if now.timestamp() >= record["native"]:
                del self._data[room]
                await self._save()
                return "native_expiry"
            ep = self._endpoint(room)
            if ((await self._node(ep, "userMode"))["value"] != "clock" or
                    (await self._override(ep))["value"] != record["value"]):
                record["yielded"] = True
                await self._save()
                return "operator_override"
            await self._write(ep, 0.0)
            del self._data[room]
            await self._save()
            return "released"

    async def expire(self, now):
        await self._load()
        return {r: await self.release(r, now=now) for r, rec in list(self._data.items())
                if now.timestamp() >= rec["expires"]}

    async def release_all(self, now):
        await self._load()
        outcomes = {}
        for r in list(self._data):
            try:
                outcomes[r] = await self.release(r, now=now)
            except Exception as exc:
                outcomes[r] = f"release_unconfirmed: {type(exc).__name__}"
        return outcomes



def _front_test_target(actual, scheduled):
    if not all(finite_temperature(t) for t in (actual, scheduled)):
        return None
    # Bosch can continue to request heat at or just above the scheduled
    # temperature. A modest overshoot is still a valid supervised hold when
    # the device reports a real, sole call. A large discrepancy needs review.
    if not -1.0 <= round(scheduled - actual, 5) < 1.0:
        return None
    # The native device accepts half-degree increments. A setback never
    # increases the current programme and is at most one degree below it.
    candidate = scheduled - 1.0
    return candidate if candidate >= 5 and candidate < actual else None


async def commission_front(hass, controller=None):
    """One admin-invoked eight-minute setback trial. Never starts boiler demand.

    Call outside the main controller tick. Only available before the Front Room
    gate is commissioned. Does not expose an arbitrary target, zone or duration.
    """
    if controller is None:
        entries = hass.config_entries.async_entries("unified_heating")
        controller = next((getattr(e, "runtime_data", None) for e in entries
                           if hasattr(getattr(e, "runtime_data", None), "bosch")), None)
    if controller is None:
        return {"verified": False, "reason": "controller_not_ready"}
    # No second writer racing the normal Bosch engine on this zone.
    if getattr(controller,"_proxy_test_active",False) or controller.g("front_room") or getattr(controller, "_front_test_active", False) or getattr(controller, "_idle_test_active",False):
        return {"verified": False, "reason": "already_enabled_or_running"}
    controller._front_test_active = True
    adapter = controller.bosch
    original_zones = adapter.enabled_zones
    observed = {}
    def policy_ok():
        snap = controller.snapshot
        return (bool(snap) and not controller.paused and not controller.closed and
                not controller.away and not snap.get("front_override_until") and
                not snap.get("preheat_until") and
                not any(snap.get("rooms", {}).get(k, {}).get("demand") is True and
                        (k in ("dining_room","front_bedroom") or
                         (controller.g("rear_bedroom") and controller.g(gate)))
                        for k,gate in (("dining_room","dining_room"),("front_bedroom","front_bedroom"),
                        ("kitchen","kitchen_water"),("rear_ensuite","sonoff"),
                        ("front_ensuite","front_ensuite_water"),("utility","utility_water"))))
    def boiler():
        vals = {}
        for name, suffix in (("ch","heatingactive"),("flame","burngas"),("dhw","tapwateractive")):
            s = hass.states.get("binary_sensor.boiler_"+suffix)
            vals[name] = getattr(s,"state",None)
        return vals
    async def statuses():
        return dict(zip(ZONES, await asyncio.gather(*(
            adapter._node(adapter._endpoint(k), "status") for k in ZONES))))
    def refusal(reason):
        return {"verified": False, "reason": reason, **observed}

    attempted = False
    try:
        if not policy_ok():
            return refusal("policy_not_eligible")
        observed["boiler_before"] = boiler()
        if any(v not in ("on","off") for v in observed["boiler_before"].values()):
            return refusal("boiler_telemetry_missing")
        if observed["boiler_before"]["dhw"] != "off" or observed["boiler_before"]["flame"] != "off":
            return refusal("wait_for_natural_burner_off")
        ep = adapter._endpoint("front_room")
        status = await statuses()
        if any(v["value"] != ("heat request" if k=="front_room" else "idle")
               for k,v in status.items()):
            return refusal("not_sole_front_call")
        air, prog, n, before = await asyncio.gather(
            adapter._node(ep,"temperatureActual"),adapter._node(ep,"temperatureHeatingSetpoint"),
            adapter._node(ep,"timeToNextSetpoint"),adapter._override(ep))
        target = _front_test_target(air["value"], prog["value"])
        zone_programmes=await adapter.native_schedules(datetime.now(timezone.utc))
        active_native=zone_programmes.get("front_room")
        if active_native is None or active_native!=prog["value"]:
            return refusal("underlying_front_programme_unconfirmed")
        observed.update(air=air["value"],programme=prog["value"],programme_crosscheck=active_native,override_before=before["value"],
                        next_switch_minutes=n["value"])
        if target is None or before["value"] != 0:
            return refusal("no_subdegree_gap_or_existing_override")
        mins=n["value"]
        if not isinstance(mins,(int,float)) or n.get("unitOfMeasure") != "mins" or not 3 <= mins <= 480:
            return refusal("native_expiry_not_confirmed")
        # Refresh device state immediately before changing the clock override.
        if not policy_ok() or boiler()["flame"]!="off":
            return refusal("eligibility_changed")
        now=datetime.now(timezone.utc)
        adapter.enabled_zones = original_zones | {"front_room"}
        attempted = True
        changed = await adapter.set_target("front_room",target,now=now,
            expires_at=now+timedelta(seconds=510),native_expiry=now+timedelta(minutes=mins))
        if changed != "applied":
            return refusal(changed)
        observed.update(applied=target,held_status=[])
        observed["valve_opening_before_pct"]=(await adapter._node(ep,"actualValvePosition"))["value"]
        deadline=asyncio.get_running_loop().time()+480
        while asyncio.get_running_loop().time()<deadline:
            await asyncio.sleep(5)
            st = await statuses()
            observed["held_status"].append(st["front_room"]["value"])
            if st["front_room"]["value"]=="idle":break
            if (not policy_ok() or not all(st[k]["value"]=="idle" for k in ZONES if k!="front_room")
                    or boiler()["dhw"]!="off"):
                break
        observed["boiler_during"] = boiler()
        observed["valve_opening_during_pct"]=(await adapter._node(ep,"actualValvePosition"))["value"]
    finally:
        try:
            # A communication failure after the gateway accepted the command can
            # leave an uncertain write. Look up the persisted claim before exit.
            if attempted and ("front_room" not in original_zones and
                    getattr(adapter,"_data",None) and "front_room" in adapter._data):
                observed["release"] = await adapter.release("front_room",now=datetime.now(timezone.utc))
        finally:
            adapter.enabled_zones=original_zones
            controller._front_test_active=False
    await asyncio.sleep(3)
    one = (await adapter._override(ep))["value"]
    await asyncio.sleep(3)
    two = (await adapter._override(ep))["value"]
    observed.update(override_after=[one,two],boiler_after=boiler())
    verified=(observed.get("release")=="released" and one==two==0 and
              "idle" in observed["held_status"])
    return {"verified":verified,"reason":"hold_and_release_verified" if verified else
            "inspect_device_response_before_enabling",**observed}



async def commission_bosch_idle(hass, controller, room):
    """Verify a temporary lower target and release on a naturally idle zone."""
    if room not in ("dining_room","front_bedroom"):
        return {"verified":False,"reason":"unsupported_zone"}
    if getattr(controller,"_proxy_test_active",False) or controller.g(room) or getattr(controller,"_idle_test_active",False) or getattr(controller,"_front_test_active",False):
        return {"verified":False,"reason":"already_enabled_or_running"}
    # Avoid changing away, preheat, or an explicit human-set target.
    if (controller.paused or controller.closed or controller.away or not controller.snapshot
            or controller.snapshot.get("preheat_until")):
        return {"verified":False,"reason":"policy_not_eligible"}
    controller._idle_test_active=True
    a=controller.bosch
    touched=False
    attempted=False
    results={"zone":room}
    try:
        ep=a._endpoint(room)
        status,prog,air,cap,manual,remaining=await asyncio.gather(
            a._node(ep,"status"),a._node(ep,"temperatureHeatingSetpoint"),a._node(ep,"temperatureActual"),
            a._override(ep),a._node(ep,"userMode"),a._node(ep,"timeToNextSetpoint"))
        expected=prog["value"]
        actual=air["value"]
        minutes=remaining["value"]
        results.update(programme=expected,air=actual,override_before=cap["value"],
                       room_status_before=status["value"],next_switch_minutes=minutes)
        if not (status["value"]=="idle" and manual["value"]=="clock" and cap["value"]==0 and
                finite_temperature(expected) and finite_temperature(actual) and actual>=expected and
                expected>=5.5 and isinstance(minutes,(float,int)) and 3<=minutes<=1440 and
                remaining.get("unitOfMeasure")=="mins"):
            return {"verified":False,"reason":"not_idle_or_no_native_expiry",**results}
        now=datetime.now(timezone.utc)
        a.enabled_zones=a.enabled_zones | {room}
        touched=True
        attempted=True
        result=await a.set_target(room,expected-0.5,now=now,
                    expires_at=now+timedelta(seconds=30),native_expiry=now+timedelta(minutes=minutes))
        if result!="applied":
            return {"verified":False,"reason":result,**results}
        await asyncio.sleep(2)
        results["override_during"]=(await a._override(ep))["value"]
        results["room_status_during"]=(await a._node(ep,"status"))["value"]
    finally:
        try:
            if attempted and getattr(a,"_data",None) and room in a._data:
                results["release"]=await a.release(room,now=datetime.now(timezone.utc))
        finally:
            if touched:a.enabled_zones=a.enabled_zones - {room}
            controller._idle_test_active=False
    await asyncio.sleep(3)
    one=(await a._override(ep))["value"]
    await asyncio.sleep(3)
    two=(await a._override(ep))["value"]
    results.update(override_after=[one,two],programme_after=(await a._node(ep,"temperatureHeatingSetpoint"))["value"],
                   room_status_after=(await a._node(ep,"status"))["value"])
    verified=(one==two==0 and results.get("release")=="released" and
              results["programme_after"]==expected and results["override_during"]==expected-0.5
              and results["room_status_after"]==results["room_status_during"]=="idle")
    return {"verified":verified,"reason":"idle_setback_and_release_verified" if verified
            else "inspect_device_response_before_enabling",**results}


# This commissioning path is intentionally separate from ordinary zone control.
# A crash in any phase leaves only frost settings in the programmed week.
_PROXY_STORE = "unified_heating.proxy_trial"
_DAYS = ("Mo","Tu","We","Th","Fr","Sa","Su")

def _programme_point(rows, local):
    if not isinstance(rows,list) or not rows:
        raise ValueError("No scheduled Bosch switchpoints")
    points={}
    for row in rows:
        day=_DAYS.index(row["d"])
        t=row["t"]
        temp=row["Th"]
        if (not isinstance(t,int) or isinstance(t,bool) or not 0<=t<1440
                or not finite_temperature(temp) or not 5<=temp<=30):
            raise ValueError("Unsupported Bosch switchpoint")
        index=day*1440+t
        if index in points and temp!=points[index]:
            raise ValueError("Ambiguous Bosch switchpoint")
        points[index]=float(temp)
    current=local.weekday()*1440+local.hour*60+local.minute
    keys=sorted(points)
    active=next((k for k in reversed(keys) if k<=current),keys[-1])
    nxt=next((k for k in keys if k>current),keys[0]+7*1440)
    midnight=local.replace(hour=0,minute=0,second=0,microsecond=0)
    next_switch=midnight+timedelta(minutes=nxt-local.weekday()*1440)
    active_index=active if active<=current else active-7*1440
    start=midnight+timedelta(minutes=active_index-local.weekday()*1440)
    return points[active],next_switch,start


def _trial_week(local):
    m=local.hour*60+local.minute
    first=((m+2+4)//5)*5
    if first+20>=24*60 or m<2:return None
    today=_DAYS[local.weekday()]
    rows=[dict(d=d,t=0,Th=5.5 if d==today else 5.0,name=0) for d in _DAYS]
    for t,heat in ((first,5.0),(first+5,5.5),(first+20,5.0)):
        rows.append(dict(d=today,t=t,Th=heat,name=0))
    return sorted(rows,key=lambda r:(_DAYS.index(r["d"]),r["t"])),first

def _week_key(rows):
    if not isinstance(rows,list) or not rows:
        raise ValueError("Empty Bosch schedule")
    return sorted((str(r["d"]), int(r["t"]),float(r["Th"]),int(r.get("name",0))) for r in rows)

async def _week_io(ep,rows=None):
    co,gw,_=ep
    path="/resource/programs/pg10/week"
    if rows is not None:
        await co.bhc.async_action_universal_put(gw,path,rows)
    node=await co.bhc.async_action_universal_get(gw,path)
    if (not isinstance(node,dict) or node.get("id")!="/programs/pg10/week" or
            node.get("type")!="weekProgram" or node.get("writeable")!=1):
        raise ValueError("Bosch programme 10 unavailable or read-only")
    return node["value"]

async def _write_week_and_verify(ep, rows, previous):
    """Bosch can acknowledge a write before its read endpoint reflects it."""
    expected = _week_key(rows)
    old = _week_key(previous)
    received = await _week_io(ep, rows)
    for delay in (0, 1, 2, 3, 4, 5):
        if delay:
            await asyncio.sleep(delay)
            received = await _week_io(ep)
        key = _week_key(received)
        if key == expected:
            return
        if key != old:
            raise ValueError("Bosch programme was changed by another writer")
    raise ValueError("Bosch programme write was not confirmed after 15 seconds")

async def _proxy_mode(ep,mode):
    co,gw,field=ep
    if field!="zn4" or mode not in ("clock","manual"):raise ValueError("Wrong Bosch zone/mode")
    await co.bhc.async_action_universal_put(gw,"/resource/zones/zn4/userMode",mode)

async def _exclusive_pg10(a,ep):
    co,gw,_=ep
    listing=await co.bhc.async_action_universal_get(gw,"/resource/zones")
    zones={r.get("id") for r in listing.get("references",[]) if r.get("id","").startswith("/zones/zn")}
    if zones!={f"/zones/zn{i}" for i in (1,2,3,4)}:return False
    which=await asyncio.gather(*(a._node(a._endpoint(r),"clockProgram") for r in ZONES))
    return all((n["value"]==10)==(r==PROXY) for r,n in zip(ZONES,which))

async def _native_window(a,ep):
    try:
        node=await a._node(ep,"openWindowDetection/status")
        if str(node.get("available","true")).lower()!="true" or str(node.get("used","true")).lower()!="true":
            return "unknown"
        value=node["value"]
        return value if value in ("open","closed") else "unknown"
    except Exception:
        return "unknown"


async def _idle_snapshot(hass,a):
    raw=await asyncio.gather(*(a._node(a._endpoint(r),"status") for r in ZONES))
    result={r:n["value"] for r,n in zip(ZONES,raw)}
    for r,suf in (("ch","heatingactive"),("flame","burngas"),("dhw","tapwateractive")):
        result[r]=getattr(hass.states.get("binary_sensor.boiler_"+suf),"state",None)
    flow = hass.states.get("sensor.boiler_curflowtemp")
    try:
        age = (datetime.now(timezone.utc)-flow.last_reported).total_seconds()
        result["boiler_feed_recent"] = 0 <= age <= 180 and 0 <= float(flow.state) <= 100
    except (TypeError, ValueError, AttributeError):
        result["boiler_feed_recent"] = False
    result["boiler_feed_source"]="ha_mqtt" if result["boiler_feed_recent"] else "unverified"
    telemetry=getattr(a,"telemetry",None)
    if telemetry is not None:
        try:sample=await telemetry.read()
        except Exception:sample=None
        if sample is not None:
            physical={k:getattr(sample,k,None) for k in ("ch","dhw","flame")}
            flags_valid=all(type(v) is bool for v in physical.values())
            flags_match=flags_valid and all(result[k]==("on" if v else "off")
                                            for k,v in physical.items())
            import time
            try:
                age=time.monotonic()-sample.sample_monotonic
                valid=(0<=age<=30 and not isinstance(sample.flow_c,bool) and
                       math.isfinite(sample.flow_c) and 0<=sample.flow_c<=100
                       and type(sample.bus_counter) is int and sample.bus_counter>=0)
            except (TypeError,ValueError,AttributeError):
                valid=False
            if not flags_match:
                result["boiler_feed_recent"]=False
                result["boiler_feed_source"]="ems_state_conflict"
                if valid and flags_valid:
                    result["ems_transition"]=physical
            elif valid:
                result["boiler_feed_recent"]=True
                result["boiler_feed_source"]="ems_validated_bus"
                result["ems_flow_c"]=sample.flow_c
                result["ems_bus_counter"]=sample.bus_counter
    result["rear_native_window"]=await _native_window(a,a._endpoint(PROXY))
    return result

def _all_quiet(s):
    return s.get("rear_native_window")=="closed" and s.get("boiler_feed_recent") is True and all(s.get(r)=="idle" for r in ZONES) and all(s.get(k)=="off" for k in ("ch","flame","dhw"))

async def _recover_trial(hass,c,store,j):
    a=c.bosch
    ep=a._endpoint(PROXY)
    manual_target=j.get("manual_target",5)
    if await _native_window(a,ep)!="closed":
        c._proxy_restore_pending=j
        return {"restored":False,"reason":"waiting_for_native_window_to_close"}
    native=await _week_io(ep)
    current=_week_key(native)
    if (current not in (_week_key(j["temporary"]),_week_key(j["original"]))
            or not await _exclusive_pg10(a,ep)):
        raise ValueError("PG10 or its zone assignments changed; leaving operator data untouched")
    mode=(await a._node(ep,"userMode"))["value"]
    current_ov=(await a._override(ep))["value"]
    if current_ov!=0:
        if mode!="clock" or current_ov not in (6.0,j.get("heat_target")):
            raise ValueError("Operator changed the rear override; leaving it untouched")
        await a._write(ep,0.0)
    if mode=="clock":
        if (await a._node(ep,"manualTemperatureHeating"))["value"]!=manual_target:
            raise ValueError("Rear manual target changed; not restoring manual mode")
        await _proxy_mode(ep,"manual")
    for _ in range(10):
        if ((await a._node(ep,"userMode"))["value"]=="manual" and
                (await a._node(ep,"manualTemperatureHeating"))["value"]==manual_target):break
        await asyncio.sleep(2)
    else:raise ValueError("Cannot confirm original rear manual idle state")
    if current!=_week_key(j["original"]):
        await _write_week_and_verify(ep,j["original"],native)
    await store.async_remove()
    c._proxy_restore_pending=None
    return {"restored":True,"mode":"manual","manual_target":float(manual_target),"programme":10}

async def recover_proxy_trial(hass,c):
    from homeassistant.helpers.storage import Store
    store=Store(hass,1,_PROXY_STORE)
    j=await store.async_load()
    if not j:return {"restored":False,"reason":"no_trial_journal"}
    return await _recover_trial(hass,c,store,j)

async def isolated_proxy_test(hass,c,*,open_rails_confirmed=False):
    """One explicit operator-approved setback. No Front Room programme edits."""
    if (not open_rails_confirmed or c.closed or c.paused or c.away or not c.g("front_room")
            or c.g(PROXY) or getattr(c,"_proxy_test_active",False) or
            getattr(c,"_front_isolation_active",False) or getattr(c,"_front_test_active",False)):
        return {"verified":False,"reason":"front_isolation_unavailable"}
    c._front_isolation_active=True
    now=lambda:datetime.now(timezone.utc)
    result={}
    attempted=False
    try:
        async with c.lock:
            start=now()
            native=c.native_exp("front_room",start)
            schedule=(await c.bosch.native_schedules(start)).get("front_room")
            if not native or not schedule or schedule<=15 or c.front>start.timestamp():
                return {"verified":False,"reason":"front_programme_or_manual_override"}
            attempted=True
            action=await c.bosch.set_target("front_room",15,now=start,expires_at=min(native,start+timedelta(minutes=27)),native_expiry=native)
            if action not in ("applied","unchanged"):
                attempted=False
                return {"verified":False,"reason":action}
        try:
            async with asyncio.timeout(max(1,(start+timedelta(minutes=26)-now()).total_seconds())):
                result=await commission_proxy(hass,c,open_rails_confirmed=True)
        except TimeoutError:
            result={"verified":False,"reason":"front_isolation_time_limit"}
        return result
    finally:
        try:
            if attempted:
                try:
                    if getattr(c,"_proxy_trial_valve",False):
                        await c.valve.release()
                finally:
                    c._proxy_trial_valve=False
                    result["front_release"]=await c.bosch.release("front_room",now=now())
                    result["front_released_utc"]=now().isoformat()
        finally:
            c._front_isolation_active=False

async def commission_proxy(hass,c,*,open_rails_confirmed=False):
    """A supervised proxy test with an independent, proved Bosch-side stop."""
    from homeassistant.helpers.storage import Store
    from zoneinfo import ZoneInfo
    if (open_rails_confirmed is not True or c.closed or c.paused or c.away or
            not c.snapshot or c.g(PROXY) or getattr(c,"_proxy_test_active",False)
            or getattr(c,"_front_test_active",False) or getattr(c,"_idle_test_active",False)):
        return {"verified":False,"reason":"flow_or_policy_not_eligible"}
    store=Store(hass,1,_PROXY_STORE)
    if await store.async_load():
        return {"verified":False,"reason":"previous_trial_recovery_outstanding"}
    a=c.bosch
    ep=a._endpoint(PROXY)
    z=ZoneInfo(hass.config.time_zone)
    now=lambda:datetime.now(timezone.utc)
    local=now().astimezone(z)
    schedule=_trial_week(local)
    if not schedule:return {"verified":False,"reason":"too_close_to_midnight"}
    planned,first=schedule
    cutoff=local.replace(hour=first//60,minute=first%60,second=0,microsecond=0)
    results=dict(verified=False)
    baseline=await _idle_snapshot(hass,a)
    def preparation_ok(s):
        # During the separately authorised Front Room setback, only the
        # harmless <=6 C probe may overlap an existing Front Room call.
        if not getattr(c,"_front_isolation_active",False):return _all_quiet(s)
        return (s.get("rear_native_window")=="closed" and s.get("boiler_feed_recent") is True
                and s.get("dhw")=="off" and s.get("front_room") in ("idle","heat request")
                and all(s.get(k)=="idle" for k in ZONES if k!="front_room"))
    if not preparation_ok(baseline):
        return dict(results,reason="existing_central_heat_or_DHW_demand",baseline=baseline)
    if (not await _exclusive_pg10(a,ep) or
            (await a._node(ep,"userMode"))["value"]!="manual" or
            (await a._node(ep,"manualTemperatureHeating"))["value"]!=5 or
            (await a._override(ep))["value"]!=0):
        return dict(results,reason="wrong_rear_mode_or_programme")
    before=await _week_io(ep)
    if not 1<=len(before)<=200: return dict(results,reason="invalid_original_programme")
    # Avoid overwriting changes made by another commissioning operation.
    if getattr(c,"_proxy_test_active",False):return dict(results,reason="trial_already_running")
    c._proxy_test_active=True
    j=dict(original=before,temporary=planned)
    try:
        await store.async_save(j)
        await _write_week_and_verify(ep,planned,before)
        if await _native_window(a,ep)!="closed":return dict(results,reason="native_window_not_closed")
        await _proxy_mode(ep,"clock")
        async def ready(expected_minutes):
            mode,ambient,temp,nxt,rem=await asyncio.gather(*(a._node(ep,k) for k in (
                "userMode","temperatureActual","temperatureHeatingSetpoint","nextSetpoint","timeToNextSetpoint")))
            return (mode["value"]=="clock" and finite_temperature(ambient["value"]) and ambient["value"]>=12
                and temp["value"]==5.5 and nxt["value"]==5 and rem.get("unitOfMeasure")=="mins"
                and 0<rem["value"]<=expected_minutes)
        for _ in range(8):
            if await ready(8):break
            await asyncio.sleep(2)
        else:return dict(results,reason="no_live_idle_switch_countdown")
        if not preparation_ok(await _idle_snapshot(hass,a)):return dict(results,reason="baseline_changed")
        # A harmless probe well below the actual head temperature must expire
        # naturally. The controller does not send the release that proves this.
        await a._write(ep,6)
        while now()<=cutoff+timedelta(seconds=70):
            if c.closed or c.paused:return dict(results,reason="test_cancelled")
            if ((await a._override(ep))["value"]==0 and
                    (await a._node(ep,"temperatureHeatingSetpoint"))["value"]==5):
                break
            await asyncio.sleep(8)
        else:return dict(results,reason="native_override_expiry_not_observed")
        results["native_expiry_proved"]=True
        while now()<cutoff+timedelta(minutes=5):
            if c.closed or c.paused:return dict(results,reason="test_cancelled")
            await asyncio.sleep(5)
        for _ in range(8):
            if await ready(15):break
            await asyncio.sleep(2)
        else:return dict(results,reason="second_idle_switch_not_confirmed")
        baseline=await _idle_snapshot(hass,a)
        if getattr(c,"_front_isolation_active",False):
            while (not _all_quiet(baseline) and preparation_ok(baseline) and not c.closed and not c.paused and
                    now()<cutoff+timedelta(minutes=8)):
                await asyncio.sleep(7)
                baseline=await _idle_snapshot(hass,a)
        results["before_heat"]=baseline
        if not _all_quiet(baseline):return dict(results,reason="competing_heat_or_native_inhibit_before_test")
        current=(await a._node(ep,"temperatureActual"))["value"]
        heat=min(30,math.ceil((current+2)*2)/2)
        remaining=(cutoff+timedelta(minutes=20)-now()).total_seconds()
        if heat<=current or not 60<=remaining<=900:return dict(results,reason="native_expiry_outside_window")
        j["heat_target"]=heat
        await store.async_save(j)
        # Final hardware preflight and no writes until both checks pass.
        if not await ready(15) or not _all_quiet(await _idle_snapshot(hass,a)):
            return dict(results,reason="last_check_not_quiet")
        if getattr(c,"_front_isolation_active",False) and c.g("sonoff"):
            c._proxy_trial_valve=True
            await c.valve.request(22,15)
            results["rear_ensuite_timed_valve_confirmed"]=True
            if not _all_quiet(await _idle_snapshot(hass,a)):
                return dict(results,reason="last_check_not_quiet_after_valve")
        await a._write(ep,heat)
        results["test_target"]=heat
        started=now()
        deadline=min(started+timedelta(minutes=13),cutoff+timedelta(minutes=20,seconds=-15))
        results["head_call_seen"]=False
        seen=False
        firing_since=None
        disagreement_since=None
        minimum_firing=45 if getattr(c,"_front_isolation_active",False) else 0
        while now()<deadline:
            s=await _idle_snapshot(hass,a)
            if s[PROXY]=="heat request" and not results["head_call_seen"]:
                results.update(head_call_seen=True,head_call_delay_s=round((now()-started).total_seconds()))
            if (c.closed or c.paused or s["dhw"]!="off" or s.get("rear_native_window")!="closed" or
                    any(s[k]!="idle" for k in ZONES if k!=PROXY)):break
            if s.get("boiler_feed_recent") is not True:
                transition=s.get("ems_transition",{})
                if transition.get("dhw") is not False:
                    results["aborted_on"]="independent_boiler_telemetry_unverified"
                    break
                # HA MQTT and the direct bus can see a burner edge seconds apart.
                # Give their CH/flame states time to converge, never an unknown DHW state.
                if disagreement_since is None:disagreement_since=now()
                if (now()-disagreement_since).total_seconds()>15:
                    results["aborted_on"]="persistent_boiler_telemetry_disagreement"
                    break
                firing_since=None
                await asyncio.sleep(2)
                continue
            disagreement_since=None
            if s.get("boiler_feed_recent") is True and s[PROXY]=="heat request" and s["ch"]=="on" and s["flame"]=="on":
                if firing_since is None:
                    firing_since=now()
                    results["flame_delay_s"]=round((now()-started).total_seconds())
                if (now()-firing_since).total_seconds()>=minimum_firing:
                    seen=True
                    results["during_heat"]=s
                    break
            else:firing_since=None
            await asyncio.sleep(2)
        # Even a failed attribution exits with an explicit release. If a
        # person has taken over the target, never erase their override.
        if await _native_window(a,ep)!="closed":
            results["reason"]="native_window_protection_active"
            return results
        got=(await a._override(ep))["value"]
        if got==heat:await a._write(ep,0)
        elif got!=0:raise ValueError("Rear override changed during test")
        if seen:
            for _ in range(90):
                s=await _idle_snapshot(hass,a)
                if _all_quiet(s):
                    results.update(verified=True,after_release=s)
                    break
                if c.closed or c.paused or s["dhw"]!="off" or any(s[k]!="idle" for k in ZONES if k!=PROXY):break
                await asyncio.sleep(5)
        results["reason"]="real_call_and_release_verified" if results["verified"] else "real_call_and_release_not_attributable"
        return results
    finally:
        try:
            results["cleanup"]=await _recover_trial(hass,c,store,j)
            if not results["cleanup"]["restored"]:results["verified"]=False
            if results.get("verified") is True:
                proof=Store(hass,1,"unified_heating.proxy_proof")
                await proof.async_save(dict(gateway=str(ep[1]),at=now().isoformat(),
                    native_expiry_proved=True,physical_call_and_release=True,restored=True))
        finally:c._proxy_test_active=False



def _runtime_week(local):
    """Allow the head and anti-cycle timer to respond before the native cutoff."""
    m=local.hour*60+local.minute
    stop=((m+11+4)//5)*5
    if m<2 or stop>=1440:return None
    today=_DAYS[local.weekday()]
    rows=[dict(d=d,t=0,Th=5.5 if d==today else 5.0,name=0) for d in _DAYS]
    rows.append(dict(d=today,t=stop,Th=5.0,name=0))
    return sorted(rows,key=lambda r:(_DAYS.index(r["d"]),r["t"])),stop


async def runtime_proxy(hass,c,*,demand,flow_confirmed,now):
    """Manage a bounded boiler request without leaving a hot point in EasyControl."""
    from homeassistant.helpers.storage import Store
    from zoneinfo import ZoneInfo
    if getattr(c,"_proxy_test_active",False):return "commissioning_in_progress"
    if not hasattr(c,"_proxy_runtime_lock"):c._proxy_runtime_lock=asyncio.Lock()
    async with c._proxy_runtime_lock:
        a=c.bosch
        store=Store(hass,1,_PROXY_STORE)
        running=getattr(c,"_proxy_runtime",None)
        allowed=(demand is True and flow_confirmed is True and c.g(PROXY) and
                 not c.paused and not c.closed)
        ts=now.timestamp()
        def record(event,reason):
            c.proxy_event={"event":event,"reason":reason,"time":now.isoformat()}
            LOG.info("Bosch spare-head request %s (%s)",event,reason)
        pending=getattr(c,"_proxy_restore_pending",None)
        if pending and ts>=getattr(c,"_proxy_recovery_after",0):
            c._proxy_recovery_after=ts+30
            state=await _recover_trial(hass,c,store,pending)
            if state["restored"]:
                c._proxy_runtime=None
                c._proxy_not_before=ts+300
                return "proxy_released"
            return state["reason"]
        if pending:return "waiting_for_native_window_to_close"
        if running:
            if not allowed or ts>=running["deadline"]:
                recovered=await _recover_trial(hass,c,store,running)
                if not recovered["restored"]:return recovered["reason"]
                c._proxy_runtime=None
                c._proxy_not_before=ts+300
                record("released","native_cutoff" if ts>=running["deadline"] else "demand_or_flow_permission_ended")
                return "proxy_released"
            if ts<getattr(c,"_proxy_poll_after",0):return "proxy_requested"
            c._proxy_poll_after=ts+30
            ep=a._endpoint(PROXY)
            st=await _idle_snapshot(hass,a)
            relevant=(await a._override(ep))["value"]
            reason=None
            if (await a._node(ep,"userMode"))["value"]!="clock" or relevant!=running["heat_target"]:
                reason="native_override_changed"
            elif st.get("rear_native_window")!="closed":
                reason="window_protection_or_unknown"
            elif st["dhw"]!="off" or st.get("ems_transition",{}).get("dhw") is True:
                reason="hot_water_or_unknown"
            elif any(st[k]!="idle" for k in ZONES if k!=PROXY):
                reason="another_bosch_room_calling_or_unknown"
            elif st.get("boiler_feed_recent") is not True:
                since=running.setdefault("unverified_since",ts)
                if ts-since<PROXY_TELEMETRY_GRACE:
                    return "proxy_waiting_for_fresh_boiler_telemetry"
                reason="boiler_telemetry_timeout"
            else:
                running.pop("unverified_since",None)
            if reason:
                recovered=await _recover_trial(hass,c,store,running)
                if not recovered["restored"]:return recovered["reason"]
                c._proxy_runtime=None
                c._proxy_not_before=ts+300
                record("yielded",reason)
                return "proxy_yielded"
            return "proxy_requested"
        if not allowed:return "no_proxy_request"
        if ts<getattr(c,"_proxy_not_before",0):return "proxy_cooldown"
        c._proxy_not_before=ts+60
        if await store.async_load():return "previous_proxy_restore_outstanding"
        ep=a._endpoint(PROXY)
        proof=await Store(hass,1,"unified_heating.proxy_proof").async_load()
        if not proof or not all(proof.get(k) is True for k in
                ("native_expiry_proved","physical_call_and_release","restored")) or proof.get("gateway")!=str(ep[1]):
            return "proxy_proof_missing"
        local=now.astimezone(ZoneInfo(hass.config.time_zone))
        schedule=_runtime_week(local)
        if not schedule:return "no_bounded_switch_available"
        baseline=await _idle_snapshot(hass,a)
        if not _all_quiet(baseline):
            if baseline.get("rear_native_window")!="closed":return "window_protection_or_unknown"
            if any(baseline.get(k)=="on" for k in ("ch","flame","dhw")) or any(
                    baseline.get(k)=="heat request" for k in ZONES):return "existing_heat_or_DHW"
            return "waiting_for_fresh_idle_confirmation"
        manual_target=(await a._node(ep,"manualTemperatureHeating"))["value"]
        if (not await _exclusive_pg10(a,ep) or
                (await a._node(ep,"userMode"))["value"]!="manual" or
                manual_target not in (5,5.5) or
                (await a._override(ep))["value"]!=0):
            return "operator_or_programme_changed"
        before=await _week_io(ep)
        rows,stop=schedule
        native=local.replace(hour=stop//60,minute=stop%60,second=0,microsecond=0)
        j=dict(original=before,temporary=rows,deadline=native.timestamp()-20,manual_target=manual_target)
        await store.async_save(j)
        try:
            await _write_week_and_verify(ep,rows,before)
            if await _native_window(a,ep)!="closed":raise ValueError("Rear native window is not closed")
            await _proxy_mode(ep,"clock")
            for _ in range(5):
                mode,cur,nxt,rem=await asyncio.gather(*(a._node(ep,k) for k in
                    ("userMode","temperatureHeatingSetpoint","nextSetpoint","timeToNextSetpoint")))
                if (mode["value"]=="clock" and cur["value"]==5.5 and nxt["value"]==5 and
                        rem.get("unitOfMeasure")=="mins" and 1<=rem["value"]<=15):
                    break
                await asyncio.sleep(2)
            else:raise ValueError("Native idle schedule/timeout not confirmed")
            air=(await a._node(ep,"temperatureActual"))["value"]
            if not finite_temperature(air) or not 12<=air<=28:
                raise ValueError("Detached Bosch head temperature unsuitable")
            j["heat_target"]=math.ceil((air+2)*2)/2
            await store.async_save(j)
            if not _all_quiet(await _idle_snapshot(hass,a)):
                raise ValueError("Other central heating request or hot water active")
            if c.closed or c.paused:raise ValueError("Controller stopped")
            await a._write(ep,j["heat_target"])
            c._proxy_runtime=j
            c._proxy_poll_after=ts+30
            record("started","bounded_native_cutoff")
            return "proxy_requested"
        except BaseException:
            c._proxy_not_before=ts+300
            await _recover_trial(hass,c,store,j)
            raise
