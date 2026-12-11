"""Scoped Zigbee2MQTT access for the installed SONOFF TRV-ZBT."""
import asyncio
import json
from .electric import ElectricFault

TOPIC = "zigbee2mqtt/0x00124b0000000001"
MODE_KEY = "temporary_mode_mode"
DURATION_KEY = "temporary_mode_duration"
TARGET_KEY = "temporary_mode_target_temperature"

class Z2mTransport:
    def __init__(self, hass):
        self.hass = hass

    async def snapshot(self):
        from homeassistant.components import mqtt
        from homeassistant.core import callback
        loop=asyncio.get_running_loop()
        fut=loop.create_future()

        @callback
        def receive(msg):
            if fut.done() or getattr(msg,"retain",False):
                return
            try:
                data=json.loads(msg.payload)
            except (TypeError,ValueError):
                return
            if isinstance(data,dict) and all(k in data for k in (MODE_KEY,DURATION_KEY,TARGET_KEY)):
                fut.set_result(data)

        unsub=await mqtt.async_subscribe(self.hass,TOPIC,receive,qos=0)
        try:
            await mqtt.async_publish(self.hass,TOPIC+"/get",json.dumps({MODE_KEY:""}),qos=0,retain=False)
            return await asyncio.wait_for(fut,8)
        finally:
            unsub()

    async def set(self, values):
        from homeassistant.components import mqtt
        if not values.keys() <= {MODE_KEY,DURATION_KEY,TARGET_KEY}:
            raise ElectricFault("Unexpected valve command")
        await mqtt.async_publish(self.hass,TOPIC+"/set",json.dumps(values),qos=0,retain=False)
