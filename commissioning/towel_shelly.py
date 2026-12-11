"""Report safe, allowlisted Shelly settings. Optional guarded set of 60s auto-off.

Never operates a relay. Verifies identity, detached input and off output before
config mutation; exits on the first mismatch. Cloud scenes are outside this API.
"""
import argparse
import json
from pathlib import Path
import sys
from urllib.request import Request, urlopen

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "custom_components/unified_heating"))
from electric import RAILS

def rpc(ip, method, **params):
    req = Request(f"http://{ip}/rpc", data=json.dumps(dict(id=1, method=method, params=params)).encode(), headers={"Content-Type":"application/json"})
    with urlopen(req, timeout=5) as response:
        data=json.load(response)
    if "result" not in data:
        raise RuntimeError(f"{method} failed")
    return data["result"]

def inspect(ip, mac):
    ident=rpc(ip,"Shelly.GetDeviceInfo")
    if ident.get("mac") != mac:
        raise RuntimeError("Unexpected device identity")
    cfg=rpc(ip,"Switch.GetConfig",id=0)
    st=rpc(ip,"Switch.GetStatus",id=0)
    return {k:cfg.get(k) for k in ("initial_state","auto_off","auto_off_delay","in_mode")} | {
        "on":st.get("output"),"watts":st.get("apower"),"model":ident["model"]
    }

def audit(ip):
    jobs=rpc(ip,"Schedule.List")["jobs"]
    methods=[(c['method'],c.get('params',{}).get('on')) for j in jobs if j.get('enable') for c in j.get('calls',[])]
    hooks=rpc(ip,"Webhook.List").get("hooks",[])
    scripts=rpc(ip,"Script.List").get("scripts",[])
    return {"enabled_schedule_actions":methods,"enabled_webhooks":sum(bool(h.get("enable")) for h in hooks),
            "installed_scripts":len(scripts)}

def main(apply):
    for name,(ip,mac) in RAILS.items():
        state=inspect(ip,mac)
        evidence=audit(ip)
        print(name, json.dumps({"before":state,"audit":evidence}))
        if not apply:continue
        if state["on"] is not False or state["initial_state"]!="off" or state["in_mode"]!="detached":
            raise RuntimeError("Expected off, boot off and detached before configuring")
        if state["watts"] is not None and abs(state["watts"]) > 3:
            raise RuntimeError("Unexpected load")
        if state["auto_off"] is not True or state["auto_off_delay"]!=60:
            rpc(ip,"Switch.SetConfig",id=0,config={"auto_off":True,"auto_off_delay":60})
        after=inspect(ip,mac)
        if after != state | {"auto_off":True,"auto_off_delay":60}:
            raise RuntimeError("Unexpected state after configuration")
        print(name, json.dumps({"after":after}))

if __name__ == "__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--set-safe-timers",action="store_true",help="Set auto-off to 60 seconds on verified off rails")
    main(p.parse_args().set_safe_timers)
