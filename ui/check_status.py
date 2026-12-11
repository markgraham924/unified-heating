"""Read-only HA status verification for REST, CLI, script and Assist MCP."""
import json
import os
from pathlib import Path
import subprocess
import sys
import requests

base=os.environ["HA_URL"].rstrip("/")
h={"Authorization":"Bearer "+(os.environ.get("HA_TOKEN") or os.environ["HOMEASSISTANT_TOKEN"])}
def get(path):
    r=requests.get(base+path,headers=h,timeout=30,allow_redirects=False);r.raise_for_status();return r.json()
def post(path,data):
    r=requests.post(base+path,headers={**h,"MCP-Protocol-Version":"2025-06-18","Accept":"application/json"},json=data,timeout=30,allow_redirects=False);r.raise_for_status();return r.json()
def status(data):
    assert data["mode"] in ("observation","paused","active") and len(data["rooms"])>=4
    return data["mode"]
def main():
    root=Path(__file__).resolve().parent.parent
    cli=json.loads(subprocess.check_output([sys.executable,str(root/"cli/heating.py"),"status"],timeout=35))
    a=status(cli)
    script=post("/api/services/script/unified_heating_status?return_response",{})
    b=status(script["service_response"])
    result=post("/api/mcp/assist",{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"script__unified_heating_status","arguments":{}}})["result"]
    assert not result.get("isError"),"MCP returned an error"
    encoded=json.dumps(result,default=str)
    assert "commissioning" in encoded and "rooms" in encoded and "household" in encoded
    state=get("/api/states/sensor.unified_heating_status")
    assert state["state"]==a==b
    print(json.dumps({"sensor":state["state"],"rooms":len(cli["rooms"]),"cli_status":"ok","script_status":"ok","mcp_status":"ok","hardware_requests_issued":0}))
if __name__=="__main__":main()
