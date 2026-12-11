"""One serialized controller. Commissioned equipment alone may receive writes."""
import asyncio
from datetime import datetime, timezone, timedelta
from math import isfinite, floor
from time import time
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.storage import Store
from .policy import AWAY_DISTANCE_MILES, BOSCH, LINKS, rooms, distance_m, presence, confirmed_ch, kitchen_circulation_is_warm, kitchen_boost_target
from .bosch import BoschAdapter
from .actuation import Actuation
from .sonoff import SonoffValve
from .kitchen import GuardedKitchen,GUARD_TOPIC
from .ems import BoilerTelemetry
from .electric import ElectricJobs, TowelRelay, RAILS, decide_electric

CLIMATE=dict(front_room="climate.front_lounge_heating",dining_room="climate.living_room_heating",front_bedroom="climate.front_bedroom_heating")
AIR=dict(kitchen="sensor.bosch_trv_rear_bedroom_temperature",utility="sensor.kitchen_temp_sensor_temperature",rear_ensuite="sensor.rear_ensuite_sensor_temperature",front_ensuite="sensor.front_ensuite_sensor_temperature")
MOVED_AFTER=datetime(2026,12,8,12,25,26,tzinfo=timezone.utc).timestamp()
PRE_MOVE={"kitchen":22.2,"utility":15.8}
PERSON=("person.resident_one","person.resident_two")
CH="binary_sensor.boiler_heatingactive"
PRICE="sensor.cutover_supplier_import_price"
SLOT="binary_sensor.predbat_low_rate_slot"
OUTPUT={r:"binary_sensor."+r+"_towel_rail_output" for r in RAILS}
def finite(x,lo=-50,hi=80):
    try:
        n=float(x)
        return n if isfinite(n) and lo<=n<=hi else None
    except (TypeError,ValueError): return None
def iso(ts):
    return datetime.fromtimestamp(ts,timezone.utc).isoformat() if ts else None

class Controller(Actuation):
    def __init__(self,hass,entry):
        self.hass=hass
        self.opts=entry.options
        self.gates={k:False for k in (*BOSCH,"sonoff","rear_bedroom","open_water_path","kitchen_element","kitchen_water","front_ensuite_water","utility_water",*(r+"_element" for r in RAILS))}
        self.gates.update(entry.data.get("commissioned",{}))
        self.g=lambda k:self.gates.get(k) is True
        self.store=Store(hass,1,"unified_heating.household")
        self.lock=asyncio.Lock()
        self.snapshot={}
        self.notify=lambda:None
        self.jobs=ElectricJobs()
        self.rails={k:TowelRelay(async_get_clientsession(hass),*v) for k,v in RAILS.items()}
        self.bosch=BoschAdapter(hass,enabled_zones=[k for k in (*BOSCH,"rear_bedroom") if self.g(k)],proxy_commissioned=self.g("rear_bedroom"))
        self.ems=BoilerTelemetry(hass)
        self.bosch.telemetry=self.ems
        self.faults={}
        self.latched=set()
        self.pre=self.front=0
        self.limits={}
        self.stops={}
        self.accounted={}
        self.lease_deadlines={}
        self.rail_comfort_until={}
        self.local_off=set()
        self.pending_showers=set()
        self.veto_epoch=0
        self.closed=False
        self.valve=SonoffValve(hass,commissioned=self.g("sonoff"))
        self.kitchen=GuardedKitchen(hass,commissioned=self.g("kitchen_water") or self.g("kitchen_element"),topic=GUARD_TOPIC)
        self.kitchen_mode=None
        self.kitchen_renew=0
        self.kitchen_retry=0
        self.flow_proof=entry.data.get("flow_proof")
        self.hold_start=self.hold_retry=0

    async def load(self):
        self.mem=await self.store.async_load() or {}
        self.paused=self.mem.get("paused",False)
        self.faults=dict(self.mem.get("faults",{}))
        # A reboot breaks proof of continuous absence. Preserve an established away cap.
        self.clocks={}
        self.away=self.mem.get("away",False)
        self.moved_seen=dict(self.mem.get("moved_seen",{}))
        self.reported_ch=None
        self.physical={}
    async def save(self):
        data=dict(paused=self.paused,away=self.away,faults=self.faults.copy(),moved_seen=self.moved_seen.copy())
        if data!=self.mem:
            await self.store.async_save(data)
            self.mem=data
    def state(self,entity,age=None):
        s=self.hass.states.get(entity) if entity else None
        if not s or s.state in ("unknown","unavailable"):return None
        # The state may refresh while this evaluation awaits the Bosch schedule.
        # Measure its age at the read, not at the start of that evaluation.
        if age is not None and not 0<=time()-s.last_reported.timestamp()<=age:return None
        return s
    def text(self,e,age=None):
        s=self.state(e,age)
        return s.state if s else None
    def num(self,e,age=None):
        return finite(self.text(e,age))
    def water(self,e):
        v=self.text(e,600)
        if v is None and e==CH and self.state("sensor.boiler_ubauptime",120) is not None:
            v=self.text(e)
        if v in ("heat request","on"):return True
        if v in ("idle","off"):return False
        return None
    def read_people(self):
        home=self.state("zone.home")
        out={}
        for p in PERSON:
            s=self.state(p)
            src=self.state(s.attributes.get("source")) if s else None
            # Use actual GPS report time and accuracy; never store or publish coordinates.
            ok=src and self.ts-src.last_reported.timestamp()<=900
            here=(s.state=="home") if s and (ok or s.state!="home") else None
            distance=None
            if here is False and home and ok:
                a=src.attributes
                try:
                    acc=finite(a.get("gps_accuracy"),0,500)
                    if acc is not None:
                        distance=distance_m(a["latitude"],a["longitude"],home.attributes["latitude"],home.attributes["longitude"])-acc
                except (KeyError,TypeError,ValueError):pass
            out[p]=(here,distance)
        return out
    async def tick(self,*_):
        async with self.lock:
            if not self.closed:await self.evaluate()
    async def evaluate(self):
        veto_epoch=self.veto_epoch
        now=datetime.now(timezone.utc)
        self.ts=ts=now.timestamp()
        people=self.read_people()
        self.clocks,self.away=presence(ts,self.clocks,self.away,people,
                                       distance_miles=self.opts.get("away_distance_miles",AWAY_DISTANCE_MILES))
        if any(h is True for h,_ in people.values()):self.pre=0
        cap=self.away and self.pre<=ts
        # Bosch's climate attribute echoes an active clock override. Reading that
        # as the schedule would feed the controller's own setback back into it.
        try:schedule=await self.bosch.native_schedules(now)
        except Exception:schedule={}
        temps,raw={},{}
        for k,id_ in CLIMATE.items():
            s=self.state(id_,900)
            temps[k]=finite(s.attributes.get("current_temperature")) if s else None
            raw[k]=self.water("sensor.bosch_trv_"+k+"_room_status")
        raw["rear_bedroom"]=self.water("sensor.bosch_trv_rear_bedroom_room_status")
        self.native_calls=raw
        sources={**CLIMATE,**AIR}
        if self.opts.get("utility_air"):sources["utility"]=self.opts["utility_air"]
        for k in AIR:
            e=sources[k]
            reading=self.state(e,900 if k=="kitchen" else 4500)
            val=finite(reading.state) if reading else None
            if k in PRE_MOVE and e==AIR[k] and not self.moved_seen.get(k):
                # A retained MQTT replay or cached Bosch reading can acquire a new HA timestamp.
                if reading and val is not None and val!=PRE_MOVE[k] and reading.last_reported.timestamp()>=MOVED_AFTER:
                    self.moved_seen[k]=True
                else:val=None
            temps[k]=val
        predbat=self.state("predbat.status")
        try:
            last=datetime.fromisoformat(predbat.attributes["last_updated"])
            fresh=0<=ts-last.timestamp()<=1200 and predbat.attributes.get("error") is False
        except (ValueError,TypeError,AttributeError,KeyError):fresh=False
        slot=self.text(SLOT)
        cheap_end=0
        try:
            begin=datetime.fromisoformat(self.state("predbat.low_rate_start").attributes["date"]).timestamp()
            end=datetime.fromisoformat(self.state("predbat.low_rate_end").attributes["date"]).timestamp()
            dated=begin<=ts<end
            if dated:cheap_end=end
        except (AttributeError,KeyError,ValueError,TypeError):dated=False
        cheap=slot=="on" and fresh and (dated or self.state(SLOT,1200) is not None)
        direct=await self.ems.read()
        ch=confirmed_ch(self.water(CH),self.text(CH),direct)
        physical=True if (True in raw.values() or ch is True) else (False if ch is False and None not in raw.values() else None)
        pump=self.text("binary_sensor.boiler_heatingpump")
        dhw=self.text("binary_sensor.boiler_tapwateractive")
        kb=self.jobs.boost_remaining("kitchen")
        electric_until=ts+kb if kb else cheap_end if cheap else 0
        kitchen_electric_ok=(self.g("kitchen_element") and "kitchen" not in self.faults
                             and direct is not None and direct.dhw is False and direct.flame is False
                             and physical is False and pump=="off" and dhw=="off" and electric_until-time()>=1)
        # Uncommissioned delivery paths cannot qualify as a second caller.
        options=dict(self.opts)
        rail_cheap=cheap and cheap_end-time()>=1
        electric_ok={r:self.g(r+"_element") and r not in self.faults and not self.paused and
                     (rail_cheap or (self.jobs.boost_remaining(r)>0 and physical is False)) for r in RAILS}
        electric_ok["kitchen"]=kitchen_electric_ok
        view,ind=rooms(temps,schedule,raw,options,cap,self.front>ts,self.latched,electric_ok)
        for k,s in view.items():
            s["temperature_source"]=sources[k]
            s["temperature_source_verified"]=temps.get(k) is not None
        hyd_capable=set(BOSCH)
        if self.g("rear_bedroom"):
            if self.g("kitchen_water"):hyd_capable.add("kitchen")
            if self.g("sonoff"):hyd_capable.add("rear_ensuite")
            for r in ("front_ensuite","utility"):
                if self.g(r+"_water"):hyd_capable.add(r)
        accepted=ind & hyd_capable
        f=view["front_room"]
        if (self.front<=ts and f["deficit"] is not None and f["deficit"]<1 and not accepted
                and (raw["front_room"] is True or self.hold_start and raw["front_room"] is not None)):
            f.update(demand=False,reason="Solo start held below 1 C deficit")
        for k in ("front_room","rear_ensuite"):
            if k not in ind and view[k]["demand"] and not accepted-{k}:
                view[k].update(demand=False,reason="Solo start held below 1 C deficit")
        for k in ind-hyd_capable:
            view[k]["reason"]="Water requested; delivery path not commissioned"
        self.latched={k for k in accepted if k in ("front_room","rear_ensuite") and (raw.get(k) is True or (k=="rear_ensuite" and any(raw.values())))}
        proxy=accepted-set(BOSCH)
        self.reported_ch=True if (physical is True or (proxy and not self.paused)) else physical
        if self.reported_ch is True:self.jobs.central_heating_requested()
        for k in self.pending_showers:
            if not self.paused and self.g(k+"_element") and self.reported_ch is False:
                self.jobs.start_drying(k,lifetime_seconds=6*3600,heating_demand=False)
                self.limits.setdefault(k,1800)
        self.pending_showers.clear()
        outputs={}
        for r in RAILS:
            boost=self.jobs.boost_remaining(r)
            dry=self.jobs.dry_remaining(r)
            comfort=(view[r]["deficit"] or 0)>0
            cheap_seconds=max(0,floor(cheap_end-time())) if cheap else 0
            room_heat=comfort and cheap_seconds>=1
            ok,reason=decide_electric(need=bool(dry),boost=bool(boost),cheap=cheap_seconds>=1,comfort=comfort,
                       heating_demand=self.reported_ch,telemetry_ok=True,
                       inhibited=self.paused or not self.g(r+"_element") or r in self.faults)
            self.rail_comfort_until[r]=cheap_end if ok and room_heat else 0
            relay=self.rails[r]
            try:
                if self.veto_epoch!=veto_epoch and not room_heat:
                    ok=False
                    reason="New central heating demand"
                if r in self.local_off:
                    self.local_off.discard(r)
                    if relay.owned and ok and ts<self.lease_deadlines.get(r,0)-2:
                        state=await relay.inspect()
                        if not state.on:
                            relay.owned=False
                            raise RuntimeError("Local Off respected. Rearm explicitly after inspection.")
                if self.g(r+"_element") and not relay.owned and self.text(OUTPUT[r])=="on":
                    observed=await relay.inspect()
                    if observed.on:
                        await relay.stop()
                        raise RuntimeError("External relay start stopped. Inspect before rearming.")
                if relay.owned and dry and r in self.accounted:
                    self.limits[r]=max(0,self.limits.get(r,1800)-max(0,ts-self.accounted[r]))
                self.accounted[r]=ts
                if ok:
                    # Bound energy delivered to a drying job independently of time waiting for price.
                    if dry and self.limits.get(r,1800)<=0:
                        self.jobs.drying.pop(r,None);dry=0
                        ok=bool(boost or room_heat)
                    if room_heat:
                        duration=min(60,cheap_seconds)
                    elif boost:
                        duration=min(60,boost)
                    else:
                        duration=min(60,cheap_seconds,dry,self.limits.get(r,1800))
                    if ok and floor(duration)>=1 and (not relay.owned or ts-self.stops.get(r,0)>=15):
                        until=cheap_end if room_heat or not boost else None
                        state=await relay.set_lease(floor(duration),until=until)
                        if state is None:
                            ok=False
                            reason="Cheap slot ended"
                        elif self.veto_epoch!=veto_epoch and not room_heat:
                            state=await relay.stop()
                            ok=False
                            reason="New central heating demand"
                        if state is not None:
                            self.physical[r]=dict(on=state.on,watts=state.watts)
                            self.stops[r]=ts
                            self.lease_deadlines[r]=min(ts+floor(duration),until) if until else ts+floor(duration)
                    elif floor(duration)<1:ok=False
                if not ok and relay.owned:
                    state=await relay.stop()
                    self.physical[r]=dict(on=state.on,watts=state.watts)
                    self.stops.pop(r,None)
            except Exception as exc:
                self.jobs.cancel(r)
                self.faults[r]=str(exc)[:180]
                if relay.owned:
                    try:await relay.stop()
                    except Exception:pass
                reason="Device fault; local timer limits output"
                ok=False
            if not ok:self.rail_comfort_until[r]=0
            if not dry:self.limits.pop(r,None)
            outputs[r]=dict(requested=ok,reason=reason,boost_until=iso(ts+boost) if boost else None,
                            drying_until=iso(ts+dry) if dry else None,feedback=self.text(OUTPUT[r]),last_verified=self.physical.get(r))
        await self.run_water(now,view,accepted,proxy)
        km=None
        kd=view["kitchen"]
        boost_target=kitchen_boost_target(kd["target"]) if kb else None
        electric_target=boost_target if kb else kd["target"]
        electric_need=(kd["temperature"] is not None and electric_target is not None
                       and kd["temperature"]<electric_target)
        if not self.paused and ts>=self.kitchen_retry:
            flow_c=self.num("sensor.boiler_curflowtemp",180)
            water_ready=kitchen_circulation_is_warm(flow_c,pump,dhw,direct,self.kitchen_mode=="water")
            if self.g("kitchen_water") and water_ready and (kd["deficit"] or 0)>0:km="water"
            elif kitchen_electric_ok and not accepted and electric_need:km="electric"
        kr="Plinth isolated; guarded equipment not commissioned" if not self.kitchen.commissioned else "Waiting for warm pump circulation or kitchen demand"
        if kb and not km:
            kr="Boost waiting for electric heat clearance" if electric_need else "Kitchen boost target reached or temperature unavailable"
        lease=min(50,floor(electric_until-time())) if km=="electric" else 50
        if lease<1:km=None
        try:
            if self.kitchen.owned and km!=self.kitchen_mode:
                await self.kitchen.stop()
                self.kitchen_mode=None
            elif km and (km!=self.kitchen_mode or ts>=self.kitchen_renew):
                await self.kitchen.request(km,lease,electric_target if km=="electric" else kd["target"])
                self.faults.pop("kitchen",None)
                self.kitchen_mode=km
                self.kitchen_renew=ts+min(20,lease)
            if km:kr="Guarded kitchen "+km+" request"
        except Exception as exc:
            self.faults["kitchen"]=str(exc)[:180]
            self.kitchen_retry=ts+60
            self.jobs.cancel("kitchen")
            try:await self.kitchen.stop()
            except Exception:pass
            self.kitchen_mode=None
            km=None
            kr="Guarded kitchen request failed"
        outputs["kitchen"]=dict(requested=bool(km),reason=kr,
                                boost_until=iso(ts+kb) if kb else None,boost_target=boost_target,drying_until=None,
                                feedback=self.text("binary_sensor.kitchen_plinth_supply_output"))
        self.snapshot=dict(mode="paused" if self.paused else "active" if any(self.gates.values()) else "observation",
            rooms=view,household="preheat" if self.pre>ts else "away" if cap else "home" if any(h is True for h,_ in people.values()) else "away not confirmed",
            preheat_until=iso(self.pre) if self.pre>ts else None,front_override_until=iso(self.front) if self.front>ts else None,
            electric=outputs,cheap_slot=cheap,tariff_fresh=bool(fresh),ch_active=ch,central_heating_demand=self.reported_ch,
            boiler_readback="live EMS bus" if direct is not None else "Home Assistant MQTT",
            spare_head_last_event=getattr(self,"proxy_event",None),
            last_decision=", ".join(sorted(accepted)) or "No eligible water request",commissioning=self.gates,
            faults=self.faults.copy(),import_price_p_kwh=self.num(PRICE,3600),
            evaluated_minute=now.replace(second=0,microsecond=0).isoformat())
        await self.save()
        self.notify()
