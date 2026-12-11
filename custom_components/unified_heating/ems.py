"""Read-only EMS-ESP telemetry for the installed Worcester boiler."""
from __future__ import annotations
import asyncio
from dataclasses import dataclass
import math
import time

BASE = "http://192.0.2.140/api/"
PATHS = ("system/info", "boiler")
# Evidence from another EMS device cannot establish that the boiler is online.
BUS_TTL = 45
BOILER_TTL = 120
PROBES = ("curflowtemp","heatblock","heatingpumpmod","exhausttemp","syspress",
          "burnstarts","heatstarts","burnworkmin","heatworkmin","pc0flow",
          "ubauptime","flamecurr","curburnpow","headertemp","absburnpow")

@dataclass(frozen=True, slots=True)
class BoilerSnapshot:
    ch: bool
    flame: bool
    dhw: bool
    flow_c: float
    sample_monotonic: float
    bus_counter: int

def _num(x):
    if isinstance(x,(int,float)) and not isinstance(x,bool) and math.isfinite(x):
        return float(x)
    raise ValueError("Invalid boiler number")

def _flag(x):
    if x is True or x == "on":return True
    if x is False or x == "off":return False
    raise ValueError("Unknown burner state")

class BoilerTelemetry:
    """Fixed, unauthenticated GETs only. One instance per controller."""
    def __init__(self,hass,*,session=None,clock=time.monotonic):
        if session is None:
            from homeassistant.helpers.aiohttp_client import async_get_clientsession
            session=async_get_clientsession(hass)
        self.session=session
        self.clock=clock
        self.lock=asyncio.Lock()
        self.reason="Waiting for live boiler observations"
        self._reset()

    def _reset(self):
        self._prev=None
        self._bus_seen=None
        self._boiler_seen=None

    async def _get(self,path):
        if path not in PATHS:
            raise ValueError("Unknown EMS resource")
        async with self.session.get(BASE+path,headers={"Cache-Control":"no-cache, no-store"},
                allow_redirects=False, timeout=3) as res:
            if res.status != 200 or res.content_type != "application/json":
                raise ValueError("Invalid EMS HTTP response")
            if res.headers.get("Age","0") not in ("0",""):
                raise ValueError("Cached EMS response")
            body=await res.json()
            if not isinstance(body,dict):
                raise ValueError("Malformed EMS JSON")
            return body

    async def read(self):
        async with self.lock:
            try:
                async with asyncio.timeout(3.5):
                    sys,boiler=await asyncio.gather(*(self._get(path) for path in PATHS))
                return self.observe(sys,boiler,self.clock())
            except (ValueError,KeyError,TypeError,OSError,TimeoutError) as exc:
                self._reset()
                self.reason=f"EMS unavailable ({type(exc).__name__})"
                return None
            except Exception as exc:
                # aiohttp.ClientError variants include protocol/connection errors.
                self._reset()
                self.reason=f"EMS request failed ({type(exc).__name__})"
                return None

    def observe(self,info,boiler,now):
        bus=info["bus"]
        dev=[d for d in info["devices"] if d.get("type")=="boiler"]
        if (info["network"].get("hostname")!="ems-esp" or info["system"].get("platform")!="ESP32"
            or info["settings"].get("fahrenheit") is not False
            or bus.get("busStatus")!="connected" or bus.get("busProtocol")!="HT3"
            or len(dev)!=1 or dev[0].get("deviceID")!="0x08" or dev[0].get("productID")!=195
            or dev[0].get("brand")!="Worcester" or "0xE4" not in dev[0].get("handlersReceived","").split()):
            raise ValueError("Unverified EMS gateway or boiler")
        counter,uptime=bus["busTelegramsReceived"],info["system"]["uptimeSec"]
        if any(type(v) is not int or v<0 for v in (counter,uptime)):
            raise ValueError("Invalid live-bus counters")
        ch,flame,dhw=(_flag(boiler[k]) for k in ("heatingactive","burngas","tapwateractive"))
        flow=_num(boiler["curflowtemp"])
        if not 0<flow<110 or (ch and dhw) or (flame and not ch and not dhw):
            raise ValueError("Inconsistent boiler telemetry")
        probes={k:_num(boiler[k]) for k in PROBES if k in boiler}
        dhw_data = boiler.get("dhw") or {}
        for key in ("curtemp","curtemp2","curflow","starts","workm","nrg","meter","gasmeter"):
            if key in dhw_data:
                probes["dhw."+key] = _num(dhw_data[key])
        if len(probes)<3:raise ValueError("Insufficient boiler process data")
        prior=self._prev
        if prior is None or now < prior[0] or now-prior[0]>BUS_TTL or uptime<prior[2] or counter<prior[1]:
            self._reset()
        else:
            if counter>prior[1]:self._bus_seen=now
            # A field must change on this identified boiler, not just elsewhere on HT3.
            if any(k in prior[3] and prior[3][k]!=v for k,v in probes.items()) or (ch,flame,dhw)!=prior[4]:
                self._boiler_seen=now
        self._prev=(now,counter,uptime,probes,(ch,flame,dhw))
        if self._bus_seen is None or now-self._bus_seen>BUS_TTL:
            self.reason="Waiting for advancing HT3 traffic"
            return None
        if self._boiler_seen is None or now-self._boiler_seen>BOILER_TTL:
            self.reason="Waiting for a fresh boiler-specific observation"
            return None
        self.reason="Live HT3 and boiler process telemetry"
        return BoilerSnapshot(ch,flame,dhw,flow,now,counter)
