"""Check operator actions without connecting to any hardware."""
import asyncio, importlib.util, sys, types
from pathlib import Path
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1]/"custom_components"/"unified_heating"
def load():
    pkg=types.ModuleType("heating_action_test")
    pkg.__path__=[str(ROOT)]
    stub=types.ModuleType("homeassistant.exceptions")
    stub.HomeAssistantError=RuntimeError
    with patch.dict(sys.modules,{"heating_action_test":pkg,"homeassistant.exceptions":stub}):
        from heating_action_test.actuation import Actuation
        from heating_action_test.electric import ElectricJobs
    class Controller(Actuation):
        def __init__(self):
            self.jobs=ElectricJobs()
            self.lock=asyncio.Lock()
            self.faults={}
            self.opts={}
            self.away=False
            self.pre=self.front=0
            self.paused=False
            self.ts=500
            self.limits={}
            self.reported_ch=False
            self.g=lambda k:k=="utility_element"
            self.snapshot={"rooms":{"kitchen":{"deficit":1}}}
            self.ticks=0
        async def evaluate(self):self.ticks+=1
    return Controller()
def test_status_read_only_and_master_pause():
    async def main():
        c=load()
        assert await c.action("status",{})==c.snapshot and c.ticks==0
        await c.action("start_boost",{"room":"utility","minutes":3})
        assert c.jobs.boost_remaining("utility")>179
        await c.action("pause",{})
        assert c.paused and c.jobs.boost_remaining("utility")==0
    asyncio.run(main())
def test_ch_veto_and_preheat():
    async def main():
        c=load()
        for ch in (True,None):
            c.reported_ch=ch
            try:await c.action("start_boost",{"room":"utility"})
            except RuntimeError:pass
            else:raise AssertionError("Expected towel veto")
        c.away=True
        await c.action("start_preheat",{})
        assert c.pre==4100
        await c.action("cancel_preheat",{})
        assert c.pre==0
    asyncio.run(main())
