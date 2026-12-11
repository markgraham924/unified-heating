"""Record only explicitly verified paths, serially, after hardware tests."""
import argparse,os,time,requests
p=argparse.ArgumentParser()
p.add_argument("paths",nargs="+")
p.add_argument("--verified",choices=["yes","no"],required=True)
args=p.parse_args()
url=os.environ["HA_URL"].rstrip("/")+"/api/"
h={"Authorization":"Bearer "+os.environ["HA_TOKEN"]}
for path in args.paths:
    value=args.verified=="yes"
    r=requests.post(url+"services/unified_heating/record_commissioning",headers=h,
                    json={"path":path,"verified":value},timeout=90)
    r.raise_for_status()
    for _ in range(50):
        r=requests.get(url+"states/sensor.unified_heating_status",headers=h,timeout=10)
        if r.ok and r.json()["state"] in ("active","paused","observation") and r.json()["attributes"].get("commissioning",{}).get(path) is value:
            print(path,value,flush=True)
            break
        time.sleep(1)
    else:raise SystemExit("Commissioning change not verified: "+path)
