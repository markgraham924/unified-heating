"""Install the bounded scripts and storage dashboard without restarting HA or calling heating actions."""
import argparse
import json
import os
import shutil
import time
from datetime import datetime, timezone
from pathlib import Path
import requests
import websocket
import yaml

HERE=Path(__file__).resolve().parent
SLUG="unified-heating"
BASE=os.environ["HA_URL"].rstrip("/")
HEADERS={"Authorization":"Bearer "+(os.environ.get("HA_TOKEN") or os.environ["HOMEASSISTANT_TOKEN"])}
LIVE=Path(os.environ["HA_CONFIG_DIR"])
def post(path,data=None):
    r=requests.post(BASE+path,json=data or {},headers=HEADERS,timeout=60,allow_redirects=False)
    if not r.ok:raise RuntimeError(f"{path}: HTTP {r.status_code}")
    return r.json()
def install():
    ws=websocket.create_connection(BASE.replace("http://","ws://").replace("https://","wss://")+"/api/websocket",timeout=30)
    ws.recv();ws.send(json.dumps({"type":"auth","access_token":HEADERS["Authorization"][7:]}))
    assert json.loads(ws.recv())["type"]=="auth_ok"
    i=0
    def call(cmd,**kwargs):
        nonlocal i
        i+=1;ws.send(json.dumps({"type":cmd,"id":i,**kwargs}))
        while True:
            r=json.loads(ws.recv())
            if r.get("id")==i:break
        if not r["success"]:raise RuntimeError((cmd,r.get("error")))
        return r.get("result")
    src=HERE/"package.yaml";dst=LIVE/"packages/unified_heating_controls.yaml";old=dst.read_bytes() if dst.exists() else None
    names=list(yaml.safe_load(src.read_text(encoding="utf8"))["script"])
    tag=datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    backup=LIVE/"codex_backups"/("unified-heating-ui-"+tag)
    backup.mkdir(parents=True)
    if old is not None:(backup/dst.name).write_bytes(old)
    exists=any(d["url_path"]==SLUG for d in call("lovelace/dashboards/list"))
    if exists:
        current=call("lovelace/config",url_path=SLUG)
        if current.get("title")!="Unified Heating":raise RuntimeError("Existing unrelated dashboard at requested path")
        (backup/"dashboard.json").write_text(json.dumps(current),encoding="utf8")
    if old!=src.read_bytes():
        if old is not None and "unified_heating_status" not in old.decode("utf8"):raise RuntimeError("Unrelated package exists")
        if any(x["entity_id"].startswith("script.") and x["state"]=="on" for x in call("get_states")):raise RuntimeError("Defer script reload while other scripts run")
        shutil.copyfile(src,dst)
        try:
            if post("/api/config/core/check_config").get("result")!="valid":raise RuntimeError("HA configuration validation failed")
            post("/api/services/script/reload")
        except Exception:
            if old is None:dst.unlink()
            else:dst.write_bytes(old)
            raise
    registry=call("config/entity_registry/list")
    mapping={x["unique_id"]:x["entity_id"] for x in registry if x.get("platform")=="script" and x.get("unique_id") in names}
    if len(mapping)!=len(names):raise RuntimeError(("Unregistered scripts",set(names)-set(mapping)))
    dashboard=json.dumps(yaml.safe_load((HERE/"dashboard.yaml").read_text(encoding="utf8")))
    for name,entity in mapping.items():dashboard=dashboard.replace('"script.'+name+'"',json.dumps(entity))
    dashboard=json.loads(dashboard)
    # perform-action targets script services identified by their package keys, even if a user renamed an entity.
    for view in dashboard["views"]:
        for card in view["cards"]:
            for button in card.get("cards",[]):
                a=button.get("tap_action",{})
                if a.get("action")=="perform-action":
                    for key,entity in mapping.items():
                        if a["perform_action"]==entity:a["perform_action"]="script."+key;break
    if not exists:call("lovelace/dashboards/create",url_path=SLUG,title="Unified Heating",icon="mdi:home-thermometer",show_in_sidebar=True,require_admin=False,mode="storage")
    call("lovelace/config/save",url_path=SLUG,config=dashboard)
    assert call("lovelace/config",url_path=SLUG)==dashboard
    exposure=call("homeassistant/expose_entity/list")["exposed_entities"]
    # Duplicate high-level rail proxies can operate physical outputs too. Explicitly
    # exclude only raw outputs and those two legacy proxies from Assist conversation.
    macs={"020000000001","020000000002","020000000003","020000000004","020000000005","020000000006"}
    raw={x["entity_id"] for x in registry if x.get("unique_id","").upper() in {m+"-SWITCH:0" for m in macs}}
    legacy={"switch.home_energy_orchestrator_front_ensuite_towel_radiator","switch.home_energy_orchestrator_rear_ensuite_towel_radiator"}
    raw|={x["entity_id"] for x in registry if x["entity_id"] in legacy}
    (backup/"exposure.json").write_text(json.dumps({e:exposure.get(e,{}) for e in set(mapping.values())|raw}),encoding="utf8")
    if raw:call("homeassistant/expose_entity",assistants=["conversation"],entity_ids=sorted(raw),should_expose=False)
    utility="switch.utility_room_towel_radiator"
    if utility in raw:call("homeassistant/expose_entity",assistants=["cloud.alexa"],entity_ids=[utility],should_expose=False)
    call("homeassistant/expose_entity",assistants=["conversation"],entity_ids=list(mapping.values()),should_expose=True)
    exposure=call("homeassistant/expose_entity/list")["exposed_entities"]
    assert all(exposure[e]["conversation"] for e in mapping.values())
    assert all(not exposure.get(e,{}).get("conversation") for e in raw)
    assert not exposure.get(utility,{}).get("cloud.alexa")
    print("Raw conversation exclusions:", sorted(raw))
    ws.close()
    for _ in range(3):
        r=requests.post(BASE+"/api/mcp/assist",headers={**HEADERS,"Accept":"application/json","MCP-Protocol-Version":"2025-06-18"},json={"jsonrpc":"2.0","id":1,"method":"tools/list","params":{}},timeout=45)
        r.raise_for_status(); tools={t["name"] for t in r.json()["result"]["tools"]}
        missing={"script__"+e.split(".",1)[1] for e in mapping.values()}-tools
        if not missing:break
        time.sleep(2)
    if missing:raise RuntimeError(("Not visible in MCP",missing))
    print(json.dumps({"dashboard_path":"/"+SLUG,"views":len(dashboard["views"]),"mcp_discovered":sorted({"script__"+e.split(".",1)[1] for e in mapping.values()}),"device_actions_called":0}))
if __name__=="__main__":install()
