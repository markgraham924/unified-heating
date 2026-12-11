"""Supervised serial off-load reboot checks, for pre-activation commissioning."""
from datetime import datetime,timezone
import json,os,time
from pathlib import Path
import requests
from towel_shelly import RAILS,inspect,rpc
def check_off(room):
    ip,mac=RAILS[room]
    s=inspect(ip,mac)
    if s['on'] is not False or s['initial_state']!='off' or s['auto_off'] is not True or s['auto_off_delay']!=60 or abs(s['watts'] or 0)>3:
        raise RuntimeError("Output or startup protection not verified off")
    return s
def verify(room):
    ip,mac=RAILS[room]
    r=requests.get(os.environ['HA_URL']+'/api/states/sensor.unified_heating_status',headers={'Authorization':'Bearer '+os.environ['HA_TOKEN']},timeout=4)
    r.raise_for_status()
    if r.json()['attributes']['commissioning'][room+'_element'] is not False:
        raise RuntimeError("Commission only while path is disabled")
    check_off(room)
    before=rpc(ip,'Sys.GetStatus')['uptime']
    if before<60:
        raise RuntimeError('Device already recently booted')
    rpc(ip,'Shelly.Reboot')
    end=time.monotonic()+45
    while time.monotonic()<end:
        time.sleep(1)
        try:
            after=rpc(ip,'Sys.GetStatus')['uptime']
        except OSError:
            continue
        if after<before:
            state=check_off(room)
            time.sleep(.8)
            state=check_off(room)
            return dict(room=room,when=datetime.now(timezone.utc).isoformat(),uptime_before_s=before,uptime_after_s=after,
                output='off',watts=state['watts'],auto_off_s=state['auto_off_delay'])
    raise RuntimeError("No confirmed restart")
