"""Install the allowlisted Shelly fan-only guard on the upstream unit."""
import json,sys,requests
from pathlib import Path
from time import sleep

HOST="http://192.0.2.41/rpc"
session=requests.Session()
session.trust_env=False
def rpc(method,**params):
    r=session.post(HOST,json=dict(id=1,method=method,params=params),timeout=5,allow_redirects=False)
    r.raise_for_status()
    result=r.json()
    if "error" in result:
        raise RuntimeError(result["error"])
    return result["result"]

assert rpc("Shelly.GetDeviceInfo")["mac"].upper()=="020000000004"
assert rpc("Switch.GetStatus",id=0)["output"] is False
cfg=rpc("Switch.GetConfig",id=0)
assert cfg["initial_state"]=="off" and cfg["auto_off"] is True and 0<cfg["auto_off_delay"]<=15
assert rpc("MQTT.GetStatus")["connected"] is True
code=Path(__file__).with_name("kitchen_fan_guard.js").read_text(encoding="ascii")
name="Kitchen fan-only warm-water guard"
scripts=rpc("Script.List")["scripts"]
assert not scripts or len(scripts)==1 and scripts[0]["name"]==name, "Existing scripts require review"
script_id=scripts[0]["id"] if scripts else rpc("Script.Create",name=name)["id"]

def read_code():
    source=""
    while True:
        reply=rpc("Script.GetCode",id=script_id,offset=len(source),len=900)
        chunk=reply["data"]
        source+=chunk
        if not chunk or len(chunk)<900:
            return source

def write_code(source):
    for i in range(0,len(source),900):
        rpc("Script.PutCode",id=script_id,code=source[i:i+900],append=i>0)
    assert read_code()==source

previous=read_code() if scripts else None
was_running=rpc("Script.GetStatus",id=script_id)["running"] if scripts else False
try:
    if was_running:
        rpc("Script.Stop",id=script_id)
    assert rpc("Switch.GetStatus",id=0)["output"] is False
    write_code(code)
    rpc("Script.Start",id=script_id)
    sleep(2)
    status=rpc("Script.GetStatus",id=script_id)
    print(status,flush=True)
    assert status["running"] and not status.get("errors")
    rpc("Script.SetConfig",id=script_id,config={"enable":True})
    assert rpc("Script.GetConfig",id=script_id)["enable"] is True
    print("Installed and verified",script_id)
except Exception:
    try:
        if rpc("Script.GetStatus",id=script_id)["running"]:
            rpc("Script.Stop",id=script_id)
        if previous:
            write_code(previous)
    finally:
        rpc("Switch.Set",id=0,on=False)
    raise
