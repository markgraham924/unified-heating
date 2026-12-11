import asyncio,copy,sys,unittest
from pathlib import Path
from unittest.mock import AsyncMock
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"custom_components/unified_heating"))
from ems import BoilerTelemetry

def inputs(n,flow=25):
    return {"system":{"uptimeSec":400+n,"platform":"ESP32"},"network":{"hostname":"ems-esp"},
        "bus":{"busStatus":"connected","busProtocol":"HT3","busTelegramsReceived":100+n},
        "settings":{"fahrenheit":False},"devices":[{"type":"boiler","deviceID":"0x08","productID":195,
        "brand":"Worcester","handlersReceived":"0xE3 0xE4"}]}, {
        "heatingactive":"off","burngas":"off","tapwateractive":"off","curflowtemp":flow,
        "ubauptime":1000,"exhausttemp":30}

class Tests(unittest.IsolatedAsyncioTestCase):
    async def test_real_progress_required(self):
        t=BoilerTelemetry(None,session=object())
        self.assertIsNone(t.observe(*inputs(0),0))
        self.assertIsNone(t.observe(*inputs(5),5))
        s=t.observe(*inputs(10,25.1),10);self.assertFalse(s.ch);self.assertFalse(s.dhw)
        self.assertIsNotNone(t.observe(*inputs(15,25.1),15))
        for i in range(25,125,10):self.assertIsNotNone(t.observe(*inputs(i,25.1),i))
        self.assertIsNone(t.observe(*inputs(135,25.1),135)) # Active bus but frozen boiler
        s,b=inputs(140,25.2);b.update(tapwateractive="on",burngas="on")
        result=t.observe(s,b,140);self.assertFalse(result.ch);self.assertTrue(result.flame and result.dhw)
    async def test_disconnect_reboot_and_unavailable(self):
        t=BoilerTelemetry(None,session=object(),clock=lambda:0)
        t.observe(*inputs(0),0)
        self.assertIsNotNone(t.observe(*inputs(5,25.1),5))
        self.assertIsNone(t.observe(*inputs(0,25.2),6))
        self.assertIsNotNone(t.observe(*inputs(10,25.3),16))
        for s in [26,36,46,56]:self.assertIsNotNone(t.observe(*inputs(10,25.3),s))
        self.assertIsNone(t.observe(*inputs(10,25.3),66))
        t._get=AsyncMock(side_effect=TimeoutError());self.assertIsNone(await t.read())
        self.assertIsNone(t.observe(*inputs(20,26),70))
        self.assertIsNone(t.observe(*inputs(200,27),285))
    async def test_bad_boiler_or_ambiguous_telemetry(self):
        t=BoilerTelemetry(None,session=object())
        for k,v in [("heatingactive","unknown"),("burngas","on"),("curflowtemp",float('nan'))]:
            s,b=inputs(10);b[k]=v;t._get=AsyncMock(side_effect=[s,b]);self.assertIsNone(await t.read())
        s,b=inputs(10);s["devices"][0]["productID"]=999;t._get=AsyncMock(side_effect=[s,b])
        self.assertIsNone(await t.read())
        s,b=inputs(10);s["bus"]["busStatus"]="disconnected";t._get=AsyncMock(side_effect=[s,b])
        self.assertIsNone(await t.read())
        s,b=inputs(10);b.update(tapwateractive='on',heatingactive='on')
        t._get=AsyncMock(side_effect=[s,b]);self.assertIsNone(await t.read())
    async def test_refuse_other_endpoints(self):
        t=BoilerTelemetry(None,session=object())
        with self.assertRaises(ValueError):await t._get("api/boiler/settings")
