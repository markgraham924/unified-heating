"""Temporary-mode adapter for Rear Ensuite SONOFF TRV-ZBT over native HA MQTT entities."""
import asyncio
from math import isfinite
from .electric import ElectricFault
from .valve_mqtt import Z2mTransport, MODE_KEY, DURATION_KEY, TARGET_KEY

PREFIX = "0x00124b0000000001_"
MODE = "select."+PREFIX+"temporary_mode_mode"
DURATION = "number."+PREFIX+"temporary_mode_duration"
TARGET = "number."+PREFIX+"temporary_mode_target_temperature"
CAL = "sensor."+PREFIX+"motor_travel_calibration_status"
FAULT = "sensor."+PREFIX+"fault_status"
WINDOW = "binary_sensor."+PREFIX+"open_window_detected"

class SonoffValve:
    """Never writes system mode, the ordinary target, or valve-position limits."""
    def __init__(self, hass, commissioned=False, *, transport=None):
        self.transport = transport if transport is not None else Z2mTransport(hass)
        self.direct = False
        self.hass = hass
        self.commissioned = commissioned
        self.owned = None
        self._lock = asyncio.Lock()

    def value(self, entity):
        state = self.hass.states.get(entity)
        if state is None or state.state in ("unavailable","unknown"):
            return None
        return state.state

    def matches(self, entity, value):
        current = self.value(entity)
        if entity == MODE:
            return current == value
        try:
            return float(current) == float(value)
        except (TypeError, ValueError):
            return False

    async def write(self, entity, value):
        domain = entity.split(".")[0]
        service, field = ("select_option", "option") if domain == "select" else ("set_value","value")
        await self.hass.services.async_call(domain, service, {"entity_id":entity,field:value}, blocking=True)
        for _ in range(24):
            if self.matches(entity,value):
                return
            await asyncio.sleep(.25)
        raise ElectricFault("Valve did not confirm temporary mode or parameter")

    def own_match(self):
        return self.owned is not None and self.matches(MODE,"timer") and self.matches(TARGET,self.owned[0]) and self.matches(DURATION,self.owned[1])

    async def request(self, target, minutes):
        if not isinstance(target,(int,float)) or not isfinite(target) or not 5 <= target <= 30 or type(minutes) is not int or not 1 <= minutes <= 30:
            raise ValueError("Invalid SONOFF timed target")
        async with self._lock:
            if not self.commissioned or self.value(CAL)!="success" or self.value(FAULT)!="none" or self.value(WINDOW)!="off":
                raise ElectricFault("Valve safety checks or commissioning incomplete")
            if self.direct or any(self.value(e) is None for e in (MODE,TARGET,DURATION)):
                self.direct = True
                state = await self.transport.snapshot()
                if state.get("fault_status") != "none" or state.get("open_window_detected") is not False:
                    raise ElectricFault("No verified healthy valve readback")
                if state[MODE_KEY] == "timer" and self.owned == (target,minutes) and state[TARGET_KEY] == target and state[DURATION_KEY] == minutes:
                    return
                if state[MODE_KEY] != "disabled":
                    raise ElectricFault("Valve temporary mode already in use")
                request = {MODE_KEY:"timer", DURATION_KEY:minutes, TARGET_KEY:target}
                self.owned = (target,minutes)
                await self.transport.set(request)
                for _ in range(3):
                    check = await self.transport.snapshot()
                    if all(check.get(k) == v for k,v in request.items()):
                        return
                    await asyncio.sleep(.4)
                raise ElectricFault("Timed valve command not confirmed")
            if self.own_match() and self.owned == (target,minutes):
                return
            if self.value(MODE) != "disabled" or any(self.value(e) is None for e in (TARGET,DURATION)):
                raise ElectricFault("Valve unavailable or temporary mode already in use")
            self.owned = None
            # Never activate timer before bounded duration and temperature are verified.
            await self.write(DURATION,minutes)
            await self.write(TARGET,target)
            if self.value(MODE) != "disabled":
                raise ElectricFault("Valve mode changed locally")
            await self.write(MODE,"timer")
            self.owned = target,minutes

    async def release(self):
        async with self._lock:
            if self.direct and self.owned:
                check = await self.transport.snapshot()
                if (check[MODE_KEY] == "timer" and
                    (check[TARGET_KEY],check[DURATION_KEY]) == self.owned):
                    await self.transport.set({MODE_KEY:"disabled"})
                    for _ in range(3):
                        if (await self.transport.snapshot())[MODE_KEY] == "disabled":
                            break
                        await asyncio.sleep(.4)
                    else:
                        raise ElectricFault("Timed valve release unconfirmed")
                self.owned = None
                return
            if self.own_match():
                await self.write(MODE,"disabled")
            self.owned = None
