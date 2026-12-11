"""Supervised commissioning of one towel rail. Never use for unattended runs.

Requires HA_URL, HA_TOKEN, --room, and explicit --supervised. The test fails
closed on stale/unknown room demand, contact loss, and all space-heating calls.
It issues only two short, bounded leases. After renewal it sends no switch
commands until the local timer has expired or an abort is required.
"""
import argparse
from datetime import datetime, timezone
import json
import os
import sys
import time
from pathlib import Path
from urllib.request import Request, urlopen
import requests
session = requests.Session()

from towel_shelly import RAILS, inspect, rpc

ZONES=("dining_room","front_room","front_bedroom","rear_bedroom")

def idle():
    # Use the current HA demand facts and Bosch readbacks, not burner state alone.
    req=Request(os.environ["HA_URL"].rstrip("/")+"/api/template",
        data=json.dumps({"template":"""{{ {
        'rooms': ["""+",".join("""[states('sensor.bosch_trv_%s_room_status'), as_timestamp(states.sensor.bosch_trv_%s_room_status.last_reported,0)]""" % (z,z) for z in ZONES)+"""],
        'central_heating_demand': state_attr('sensor.unified_heating_status','central_heating_demand'),
        'heating': states('binary_sensor.boiler_heatingactive'),
        'pump': states('binary_sensor.boiler_heatingpump'),
        'flame': states('binary_sensor.boiler_burngas')
        } | to_json }}"""}).encode(),
        headers={"Content-Type":"application/json","Authorization":"Bearer "+os.environ["HA_TOKEN"]})
    with session.post(req.full_url, data=req.data, headers=dict(req.header_items()), timeout=(2,4)) as r:
        r.raise_for_status()
        states=r.json()
    now=time.time()
    if (not all(v=="idle" and 0<=now-ts<180 for v,ts in states["rooms"])
        or states["central_heating_demand"] is not False or states["heating"]!="off" or states["flame"]!="off"):
        raise RuntimeError(f"Space-heating idle state is not verified ({states})")

def one(room):
    ip,mac=RAILS[room]
    before=inspect(ip,mac)
    if (before["on"] is not False or before["initial_state"]!="off" or before["in_mode"]!="detached"
            or not before["auto_off"] or before["auto_off_delay"]!=60):
        raise RuntimeError("Unsafe relay starting configuration")
    idle()
    for other,(peer,peer_mac) in RAILS.items():
        peer_state=inspect(peer,peer_mac)
        if peer_state["on"] is not False or abs(peer_state["watts"] or 0)>3:
            raise RuntimeError("Another rail is on or reports unexpected load")
    idle()
    began=time.monotonic()
    commanded=False
    renewed=None
    off_at=None
    peak=0
    try:
        commanded=True
        rpc(ip,"Switch.Set",id=0,on=True,toggle_after=9)
        while True:
            idle()
            st=rpc(ip,"Switch.GetStatus",id=0)
            now=time.monotonic()
            if type(st.get("output")) is not bool or st.get("errors"):
                raise RuntimeError("Invalid switch feedback")
            if st.get("apower") is not None: peak=max(peak,st["apower"])
            if renewed is None:
                if not st["output"]:
                    raise RuntimeError("Start or prior lease did not hold")
                if now-began>=4:
                    if now-began>=8:
                        raise RuntimeError("Too late for safe renewal")
                    rpc(ip,"Switch.Set",id=0,on=True,toggle_after=14)
                    renewed=time.monotonic()
            elif st["output"]:
                if off_at is not None: raise RuntimeError("Unexpected restart")
                if now-renewed>18:raise RuntimeError("Local timer did not switch off")
            elif off_at is None:
                off_at=now
                if not 12<=off_at-renewed<=18:
                    raise RuntimeError("Unexpected shutdown time or failed lease renewal")
            elif now-off_at>=5:
                last=inspect(ip,mac)
                if last["on"] is not False or abs(last["watts"] or 0)>3:
                    raise RuntimeError("Unexpected load after local shutdown")
                if last["watts"] is not None and peak<30:raise RuntimeError("No measured heating load confirmed")
                commanded=False
                return {"room":room,"time":datetime.now(timezone.utc).isoformat(),"renewal_after_s":round(renewed-began,2),
                    "local_off_after_renewal_s":round(off_at-renewed,2),"watts_peak":peak if last["watts"] is not None else None,
                    "watts_final":last["watts"],"restart_observed":False}
            time.sleep(.65)
    finally:
        if commanded:
            # Identity must still match. A timeout on the write leaves the device lease in force.
            if rpc(ip,"Shelly.GetDeviceInfo").get("mac")==mac:rpc(ip,"Switch.Set",id=0,on=False)
            print("Aborted; off readback:", inspect(ip,mac),file=sys.stderr)

if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--room",choices=list(RAILS),required=True)
    p.add_argument("--supervised",action="store_true",required=True)
    args=p.parse_args()
    print(json.dumps(one(args.room)))
