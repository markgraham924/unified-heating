"""Read-only heating observations. Counts only time and events actually seen by HA."""
from datetime import timedelta

from homeassistant.components.sensor import SensorEntity, SensorStateClass
from homeassistant.core import callback
from homeassistant.helpers.event import async_track_state_change_event, async_track_time_interval
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .tracking_counts import Counts, ROOMS, number

STATUS="sensor.unified_heating_status"
FLAME="binary_sensor.boiler_burngas"
CH="binary_sensor.boiler_heatingactive"
DHW="binary_sensor.boiler_tapwateractive"
METERS={"rear_ensuite":"sensor.rear_ensuite_radiator_energy","utility":"sensor.shelly1pmmini_020000000003_switch_0_energy"}

class Tracker:
    def __init__(self,hass):
        self.hass=hass
        self.store=Store(hass,1,"unified_heating.observed_metrics")
        self.data=Counts()
        self.listeners=set()
        self.unsubs=[]
        self.next_save=0

    async def start(self):
        d=await self.store.async_load() or {}
        self.data.date=d.get("date")
        self.data.daily=d.get("daily",{})
        self.data.last_run=d.get("last_run")
        self.data.room_seen=set(d.get("room_seen",[]))
        self.data.meter_seen=set(d.get("meter_seen",[]))
        self.unsubs=[async_track_state_change_event(self.hass,[STATUS,FLAME,CH,DHW,*METERS.values()],self.update),
                     async_track_time_interval(self.hass,self.update,timedelta(seconds=30))]
        self.update()

    @callback
    def update(self,*_):
        h=self.hass
        def stat(e):
            s=h.states.get(e)
            return s.state if s else None
        def binary(e):
            return {"on":True,"off":False}.get(stat(e))
        flame,ch,dhw=map(binary,(FLAME,CH,DHW))
        active=None if None in (flame,ch,dhw) else flame and ch and not dhw
        s=h.states.get(STATUS)
        rooms=(s.attributes.get("rooms") or {}) if s and s.state not in {"unavailable","unknown"} else {}
        deficits={k:number(v.get("deficit")) for k,v in rooms.items() if isinstance(v,dict)}
        meters={k:number(stat(entity)) for k,entity in METERS.items()}
        now=dt_util.now()
        self.data.sample(now.timestamp(),now.replace(hour=0,minute=0,second=0,microsecond=0).timestamp(),now.date().isoformat(),dict(active=active,flame=flame,deficits=deficits,meters=meters))
        for e in self.listeners:e.async_write_ha_state()
        if now.timestamp() >= self.next_save:
            self.next_save=now.timestamp()+60
            self.store.async_delay_save(self.snapshot,1)

    @callback
    def snapshot(self):
        d=self.data
        return {"date":d.date,"daily":d.daily,"last_run":d.last_run,"room_seen":sorted(d.room_seen),"meter_seen":sorted(d.meter_seen)}

class Metric(SensorEntity):
    _attr_should_poll=False
    _attr_state_class=SensorStateClass.MEASUREMENT
    def __init__(self,tracker,key,label,unit):
        self.tracker=tracker;self.key=key
        self._attr_name="Unified Heating "+label
        self._attr_unique_id="unified_heating_metric_"+key
        self._attr_native_unit_of_measurement=unit
    @property
    def native_value(self):
        d=self.tracker.data
        k=self.key
        if k=="last_run":return d.last_run
        if k in ROOMS and k not in d.room_seen:return None
        if k.startswith("kwh_") and k[4:] not in d.meter_seen:return None
        return round(d.daily.get(k,0),3)
    async def async_added_to_hass(self):
        self.tracker.listeners.add(self)
    async def async_will_remove_from_hass(self):
        self.tracker.listeners.discard(self)
        if not self.tracker.listeners:
            for remove in self.tracker.unsubs:remove()
            await self.tracker.store.async_save(self.tracker.snapshot())

async def entities(hass):
    t=Tracker(hass)
    await t.start()
    rows=[("starts","CH starts observed today","starts"),("ch_minutes","CH flame minutes today","min"),("ch_observed","CH monitoring minutes today","min"),("last_run","last completed CH flame run","min")]
    rows += [(k,k.replace("_"," ")+" minutes below target today","min") for k in ROOMS]
    rows += [("kwh_"+k,k.replace("_"," ")+" metered energy today","kWh") for k in METERS]
    return [Metric(t,*row) for row in rows]
