"""Issue a bounded Unified Heating action through Home Assistant's authenticated REST API."""
import argparse
import json
import os
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import Request, build_opener, HTTPRedirectHandler

ACTIONS = ("status", "pause", "resume", "start_preheat", "cancel_preheat", "start_boost",
           "cancel_boost", "request_drying", "cancel_drying", "front_override", "cancel_front_override")
ROOMS = ("kitchen", "front_ensuite", "rear_ensuite", "utility")
ROOM_ACTIONS = {"start_boost", "cancel_boost", "request_drying", "cancel_drying"}
TIMED = {"start_preheat", "start_boost", "request_drying", "front_override"}

class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("action", choices=ACTIONS)
    p.add_argument("--room",choices=ROOMS)
    p.add_argument("--minutes",type=int)
    a=p.parse_args()
    if (a.action in ROOM_ACTIONS) != bool(a.room):
        p.error("--room is required only for boosts and drying jobs")
    if a.room=="kitchen" and a.action in {"request_drying","cancel_drying"}:
        p.error("the kitchen has no drying rail")
    if a.minutes is not None and (a.action not in TIMED or a.minutes < 1 or (a.action=="start_boost" and a.minutes>30)):
        p.error("--minutes must be positive, apply to a timed action, and be at most 30 for an electric boost")
    base=os.environ.get("HA_URL","").rstrip("/")
    token=os.environ.get("HA_TOKEN") or os.environ.get("HOMEASSISTANT_TOKEN")
    loc=urlsplit(base)
    if not token or loc.scheme not in {"http","https"} or not loc.hostname or loc.username or loc.password or loc.query or loc.fragment:
        p.error("set HA_URL and HA_TOKEN (or HOMEASSISTANT_TOKEN) for your Home Assistant instance")
    body={k:v for k,v in {"room":a.room,"minutes":a.minutes}.items() if v is not None}
    req=Request(base+"/api/services/unified_heating/"+a.action+"?return_response",
                data=json.dumps(body).encode(),headers={"Authorization":"Bearer "+token,"Content-Type":"application/json"},method="POST")
    try:
        with build_opener(NoRedirect()).open(req, timeout=30) as r: result=json.load(r)
    except HTTPError as e:
        try: detail=json.loads(e.read(4096)).get("message")
        except (ValueError,AttributeError): detail=None
        p.exit(1,f"Home Assistant returned HTTP {e.code} for {a.action}"+(f": {detail}" if detail else "")+"\n")
    except (URLError,TimeoutError):
        p.exit(1,"Home Assistant did not confirm the request. Check status before retrying.\n")
    print(json.dumps(result.get("service_response",result) if isinstance(result,dict) else {"action":a.action,"accepted":True},indent=2))

if __name__=="__main__":main()
