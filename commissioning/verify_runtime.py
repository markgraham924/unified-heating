"""Read-only post-deployment checks. No equipment commands or credential output."""
import os,time,requests
url=os.environ["HA_URL"].rstrip("/")+"/api/"
headers={"Authorization":"Bearer "+os.environ["HA_TOKEN"]}
def state(e):
    r=requests.get(url+"states/"+e,headers=headers,timeout=10)
    return r.json() if r.ok else {}
name="sensor.unified_heating_status"
s=state(name)
assert s["state"] in ("active","paused","observation")
t=s.get("last_reported",s["last_updated"])
for _ in range(27):
    time.sleep(3)
    n=state(name)
    if n.get("last_reported",n.get("last_updated"))!=t:break
else:raise SystemExit("Heating status did not refresh within 81 seconds")
a=n["attributes"]
assert len(a["rooms"])==7 and not a["faults"], a.get("faults")
print("Active updates verified.",n["state"],"household:",a["household"])
print("Passed gates:",[k for k,v in a["commissioning"].items() if v])
print("Unverified paths:",[k for k,v in a["commissioning"].items() if not v])
