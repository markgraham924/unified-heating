"""Check timer acknowledgement ordering without an MQTT broker or valve."""
import asyncio
import importlib
import json
from pathlib import Path
import sys
from types import ModuleType, SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1] / "custom_components" / "unified_heating"


def test_timer_readback_ignores_old_reports():
    async def run():
        package = ModuleType("heating_valve_test")
        package.__path__ = [str(ROOT)]
        core = ModuleType("homeassistant.core")
        core.callback = lambda func: func
        parts = ModuleType("homeassistant.components")
        unsubscribe = []
        observed = []
        handle = None
        fields = {"temporary_mode_duration": 5, "temporary_mode_target_temperature": 18}

        def emit(mode, *, retain=False, duration=5):
            data = {**fields, "temporary_mode_mode": mode, "temporary_mode_duration": duration}
            handle(SimpleNamespace(payload=json.dumps(data), retain=retain))
            observed.append(mode)

        async def subscribe(hass, topic, callback, qos):
            nonlocal handle
            handle = callback
            emit("timer")  # Notification before the read was sent.
            return lambda: unsubscribe.append(True)

        async def publish(*args, **kwargs):
            emit("timer", retain=True)
            emit("disabled")
            emit("timer", duration=15)
            asyncio.get_running_loop().call_soon(emit, "timer")

        parts.mqtt = SimpleNamespace(async_subscribe=subscribe, async_publish=publish)
        with patch.dict(sys.modules, {"heating_valve_test": package, "homeassistant.core": core,
                                      "homeassistant.components": parts}):
            module = importlib.import_module("heating_valve_test.valve_mqtt")
            expected = {**fields, "temporary_mode_mode": "timer"}
            assert await module.Z2mTransport(None).snapshot(expected=expected) == expected
        assert observed == ["timer", "timer", "disabled", "timer", "timer"]
        assert unsubscribe == [True]

    asyncio.run(run())
