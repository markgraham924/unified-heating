"""Water and operator actions, shared by dashboard, Assist, MCP and CLI."""
from datetime import timedelta
from math import floor
from homeassistant.exceptions import HomeAssistantError
from .policy import BOSCH, LINKS, kitchen_boost_target
from .electric import RAILS

class Actuation:
    async def run_water(self,now,view,accepted,proxy):
        from .controller import CLIMATE
        from .bosch import runtime_proxy
        if self.paused:
            for k,res in (await self.bosch.release_all(now)).items():
                if "unconfirmed" in res:self.faults["release_"+k]=res
            await self.valve.release()
            if self.g("rear_bedroom"):
                await runtime_proxy(self.hass,self,demand=False,flow_confirmed=False,now=now)
            return
        enabled=[k for k in BOSCH if self.g(k)]
        for k in enabled:
            if k=="front_room" and (getattr(self,"_front_test_active",False) or getattr(self,"_front_isolation_active",False)):continue
            try:
                target=None
                v=view[k]
                normal=v["scheduled"]
                if normal is not None and v["target"]<normal:target=v["target"]
                hold=(k=="front_room" and self.front<=self.ts and v["reason"]=="Solo start held below 1 C deficit"
                      and all(self.native_calls.get(other) is False for other in ("dining_room","front_bedroom","rear_bedroom"))
                      and not (accepted-{"front_room"}))
                if hold:
                    if not self.hold_start and self.water("sensor.bosch_trv_front_room_room_status") is True and self.ts>=self.hold_retry:
                        self.hold_start=self.ts
                    if self.hold_start and self.ts-self.hold_start>=2700:
                        self.hold_start=0
                        self.hold_retry=self.ts+600
                    if self.hold_start:target=max(5,v["target"]-1)
                elif k=="front_room" and self.hold_start:
                    self.hold_start=0
                    self.hold_retry=self.ts+600
                if target is None:
                    result=await self.bosch.release(k,now=now)
                else:
                    ttl=self.native_exp(k,now)
                    if ttl is None:
                        result="Native expiry unavailable"
                    else:
                        result=await self.bosch.set_target(k,floor(target*2)/2,now=now,expires_at=min(ttl,now+timedelta(minutes=45)),native_expiry=ttl)
                v["bosch_action"]=result
            except Exception as exc:
                self.faults["bosch_"+k]=str(exc)[:180]
        if self.g("sonoff") and not getattr(self,"_proxy_trial_valve",False):
            try:
                r=view["rear_ensuite"]
                if r["demand"] and r["target"] is not None and (proxy or self.reported_ch is True):
                    await self.valve.request(min(30,r["target"]),15 if "rear_ensuite" in proxy else 5)
                    self.faults.pop("sonoff",None)
                else:await self.valve.release()
            except Exception as exc:
                self.faults["sonoff"]=str(exc)[:180]
                proxy=proxy-{"rear_ensuite"}
        if self.g("rear_bedroom"):
            flow=self.water(self.flow_proof) if self.flow_proof else self.g("open_water_path")
            try:
                result=await runtime_proxy(self.hass,self,demand=bool(proxy),flow_confirmed=flow is True,now=now)
                if result=="proxy_requested":self.faults.pop("proxy",None)
                for k in proxy:view[k]["proxy_action"]=result
            except Exception as exc:self.faults["proxy"]=str(exc)[:180]
        await self.bosch.expire(now)
    def native_exp(self,k,now):
        s=self.state("sensor.bosch_trv_"+k+"_minutes_to_next_target",600)
        if not s:return None
        try:
            mins=float(s.state)
            cutoff=s.last_reported+timedelta(minutes=mins)
            native=getattr(self.bosch,"native_switches",{}).get(k)
            if native is None or abs((native-cutoff).total_seconds())>300:return None
            return min(cutoff,native) if now<min(cutoff,native) and 0<mins<=1440 else None
        except (TypeError,ValueError,OverflowError):return None

    async def action(self,name,data):
        async with self.lock:
            if name=="status":return self.snapshot
            if name not in ("pause","cancel_boost","cancel_drying","cancel_preheat","cancel_front_override"):
                await self.evaluate()
            room=data.get("room")
            minutes=data.get("minutes")
            if name=="pause":
                self.paused=True
                self.pre=self.front=0
                for k in LINKS:self.jobs.cancel(k)
            elif name=="resume":self.paused=False
            elif name in ("cancel_boost","cancel_drying"):
                (self.jobs.boosts if name=="cancel_boost" else self.jobs.drying).pop(room,None)
            elif name=="cancel_preheat":self.pre=0
            elif name=="cancel_front_override":self.front=0
            elif self.paused:raise HomeAssistantError("Heating control is paused.")
            elif name=="start_preheat":
                if not self.away:raise HomeAssistantError("Away is not active. Normal room schedules already apply.")
                if self.pre<=self.ts:self.pre=self.ts+60*(minutes or 60)
            elif name=="front_override":
                if self.front<=self.ts:self.front=self.ts+60*(minutes or 45)
            elif name in ("start_boost","request_drying"):
                if room!="kitchen" and self.reported_ch is not False:
                    raise HomeAssistantError("Central heating is requested or its state is unknown.")
                if room in self.faults or not self.g(room+"_element"):
                    raise HomeAssistantError(f"{room}: electric heating has not passed commissioning or is locked out.")
                if room=="kitchen":
                    status=self.snapshot["rooms"][room]
                    target=kitchen_boost_target(status["target"])
                    if status["temperature"] is None or target is None:
                        raise HomeAssistantError("Kitchen temperature or scheduled target is unavailable.")
                    if status["temperature"]>=target:
                        raise HomeAssistantError(f"Kitchen is already at its boost target ({target:g} °C).")
                if name=="start_boost":
                    self.jobs.start_boost(room,minutes,maximum=self.opts.get(room+"_boost_max",30),heating_demand=self.reported_ch)
                else:
                    if not self.jobs.dry_remaining(room):
                        self.limits[room]=60*(minutes or 30)
                        self.jobs.start_drying(room,lifetime_seconds=24*3600,heating_demand=self.reported_ch)
            await self.evaluate()
            return self.snapshot
