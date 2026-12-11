import asyncio,sys,time,aiohttp,json
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'custom_components/unified_heating'))
from ems import BoilerTelemetry,BASE
from dataclasses import asdict

async def run():
    async with aiohttp.ClientSession(connector=aiohttp.TCPConnector(resolver=aiohttp.ThreadedResolver())) as session:
        t=BoilerTelemetry(None,session=session)
        before=(await t._get("system/info"))["bus"]["busWrites"]
        start=time.monotonic()
        for i in range(48):
            b=await t.read()
            print(round(time.monotonic()-start,1),t.reason,flush=True)
            if b:
                after=(await t._get("system/info"))["bus"]["busWrites"]
                print(json.dumps({"telemetry":asdict(b),"gateway_bus_writes_before":before,
                        "gateway_bus_writes_after":after}),flush=True)
                return
            await asyncio.sleep(5)
        raise RuntimeError("No changing boiler observation during monitoring")
if __name__=='__main__':asyncio.run(run())
