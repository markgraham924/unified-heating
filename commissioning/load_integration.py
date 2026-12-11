"""Register the installed integration. An optional explicit --restart discovers a new domain."""
import os,time,requests,sys
from pathlib import Path
url=os.environ.get("HA_URL","http://homeassistant.local:8123").rstrip("/")+"/api/"
h={"Authorization":"Bearer "+os.environ["HA_TOKEN"]}
def get(p):return requests.get(url+p,headers=h,timeout=10)
def post(p,d=None):return requests.post(url+p,headers=h,json=d or {},timeout=60)
before=time.time()
if "--restart" in sys.argv:
    assert post("config/core/check_config").json()["result"]=="valid"
    try:post("services/homeassistant/restart").raise_for_status()
    except requests.ConnectionError:pass  # Core can close HTTP during shutdown.
    time.sleep(20)
for _ in range(150):
    try:
        if get("config").json().get("state")=="RUNNING":break
    except (ValueError,requests.RequestException):pass
    time.sleep(4)
else:raise SystemExit("Home Assistant did not become ready")
entries=get("config/config_entries/entry").json()
if not any(e.get("domain")=="unified_heating" for e in entries):
    r=post("config/config_entries/flow",{"handler":"unified_heating","show_advanced_options":False})
    print(r.status_code,r.text[:450],flush=True)
    r.raise_for_status()
for _ in range(40):
    s=get("states/sensor.unified_heating_status")
    if s.ok and s.json()["state"] in ("active","paused","observation"):
        print("Heating status",s.json()["state"],s.json()["attributes"].get("faults"),flush=True);break
    time.sleep(3)
else:raise SystemExit("Status sensor not ready")
