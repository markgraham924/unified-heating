"""Guarded plinth control over the dedicated, local MQTT protocol."""
import asyncio
import json
import secrets
import time
from math import isfinite
from .electric import ElectricFault

GUARD_TOPIC = "unified_heating/kitchen_guard/v1"
DEVICE_IDS = {"master":"020000000004","fan":"020000000005","element":"020000000006"}

class KitchenGuardTransport:
    """No raw relay topics. Only requests freshly confirmed by the combined guard."""
    def __init__(self, hass, topic):
        if topic != GUARD_TOPIC:
            raise ValueError("Unknown kitchen controller topic")
        self.hass = hass
        self.topic = topic

    async def _exchange(self, op, fields=None):
        from homeassistant.components import mqtt
        from homeassistant.core import callback
        nonce = secrets.token_hex(16)
        fut = asyncio.get_running_loop().create_future()

        @callback
        def receive(msg):
            if fut.done() or getattr(msg, "retain", False):
                return
            try:
                body = json.loads(msg.payload)
            except (ValueError,TypeError):
                return
            if (isinstance(body, dict) and body.get("v") == 1 and body.get("op") == op
                and body.get("id") == nonce and body.get("devices") == DEVICE_IDS):
                fut.set_result(body)

        unsub = await mqtt.async_subscribe(self.hass, self.topic+"/response", receive, qos=0)
        try:
            body = dict(v=1, op=op, id=nonce, devices=DEVICE_IDS, command_expires_utc=time.time()+5)
            body.update(fields or {})
            await mqtt.async_publish(self.hass,self.topic+"/request",json.dumps(body),qos=0,retain=False)
            try:
                ack = await asyncio.wait_for(fut, 5)
            except TimeoutError as error:
                raise ElectricFault("Guarded kitchen controller did not acknowledge") from error
            if ack.get("ok") is not True:
                raise ElectricFault("Guarded kitchen controller rejected command")
            return ack
        finally:
            unsub()

    async def verify_local_guard(self):
        r = await self._exchange("health")
        flags = ("commissioned","independent_guard","watchdog","fan_feedback_valid",
                 "pipe_inputs_valid","overrun_available","local_lease_enforced")
        return (all(r.get(k) is True for k in flags) and r.get("fault_latched") is False
                and type(r.get("lease_limit_s")) is int and 1 <= r["lease_limit_s"] <= 60)

    async def verify_water_guard(self):
        r = await self._exchange("health")
        return ((r.get("water_only") is True or r.get("water_available") is True)
                and r.get("local_lease_enforced") is True
                and r.get("fault_latched") is False)

    async def request_lease(self, mode, seconds, target):
        ack = await self._exchange("request",dict(mode=mode,lease_s=seconds,target_c=target))
        if not (ack.get("mode") == mode and ack.get("target_c") == target
                and type(ack.get("remaining_s")) is int and 0 < ack["remaining_s"] <= seconds
                and ack.get("local_permit") is True and ack.get("fault_latched") is False):
            raise ElectricFault("Kitchen lease confirmation invalid")
        return ack

    async def cancel_and_verify(self):
        ack = await self._exchange("stop")
        watts = ack.get("element_watts")
        if (ack.get("element_on") is not False or not isinstance(watts, (int,float)) or
            not isfinite(watts) or not 0 <= watts <= 3 or ack.get("remaining_s") != 0):
            raise ElectricFault("Kitchen stop not confirmed")
        return ack

class GuardedKitchen:
    """The isolated installation has no compatible commissioned endpoint."""
    def __init__(self, hass, commissioned=False, *, topic=None, guarded_controller=None):
        self.hass = hass
        self.commissioned = commissioned
        self.controller = guarded_controller or (KitchenGuardTransport(hass,topic) if topic else None)
        self.owned = False

    async def request(self, mode, seconds, target):
        if mode not in ("electric","water") or type(seconds) is not int or not 1 <= seconds <= 60:
            raise ValueError("Invalid mode or local lease duration")
        if not isinstance(target,(int,float)) or not isfinite(target) or not 5 <= target <= 30:
            raise ValueError("Invalid kitchen target")
        if not self.commissioned or self.controller is None:
            raise ElectricFault("Kitchen plinth isolated; no commissioned local controller")
        verify = (getattr(self.controller, "verify_water_guard", self.controller.verify_local_guard)
                  if mode == "water" else self.controller.verify_local_guard)
        if not await verify():
            raise ElectricFault("Kitchen local guard unavailable")
        self.owned = True
        return await self.controller.request_lease(mode,seconds,target)

    async def stop(self):
        if self.controller is not None and self.owned:
            result = await self.controller.cancel_and_verify()
            self.owned = False
            return result
