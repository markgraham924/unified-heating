"""Supervised, one-minute Utility boost through the live HA service."""
import os,sys,json,time
from pathlib import Path
import requests
from towel_shelly import RAILS,inspect,rpc
from verify_towel import idle
base=os.environ['HA_URL'].rstrip('/')
h={'Authorization':'Bearer '+os.environ['HA_TOKEN']}
s=requests.Session();s.headers.update(h)
ip,mac=RAILS['utility']
def info():
    r=s.get(base+'/api/states/sensor.unified_heating_status',timeout=5);r.raise_for_status();return r.json()['attributes']
def action(name,payload):
    r=s.post(base+'/api/services/unified_heating/'+name+'?return_response',json=payload,timeout=25);r.raise_for_status()
    return r.json()
def verify():
    idle()
    attrs=info(); rail=inspect(ip,mac)
    if attrs.get('cheap_slot') is not False or attrs.get('commissioning',{}).get('utility_element') is not True or rail['on'] is not False:
        raise RuntimeError('Paid boost test preconditions not met')
    command_sent=False;started=False;peak=0; end_confirmed=False;cancelled=False
    try:
        command_sent=True
        resp=action('start_boost',{'room':'utility','minutes':1})
        started=True;print('Service accepted',flush=True)
        for _ in range(12):
            idle()
            status=rpc(ip,'Switch.GetStatus',id=0)
            if status.get('output') and isinstance(status.get('apower'),(int,float)):
                peak=max(peak,status['apower'])
            if peak>30:break
            time.sleep(.4)
        if not peak>30:raise RuntimeError('Utility heating load not confirmed')
        action('cancel_boost',{'room':'utility'})
        cancelled=True
        for _ in range(8):
            st=inspect(ip,mac)
            if st['on'] is False and st['watts'] is not None and abs(st['watts'])<=3:
                end_confirmed=True;break
            time.sleep(.3)
        if not end_confirmed:raise RuntimeError('Utility stop not confirmed')
        attrs=info()
        if attrs['electric']['utility']['boost_until'] or attrs['electric']['utility']['requested']:
            raise RuntimeError('Boost still present in HA')
        result=dict(room='utility',outside_cheap_slot=True,requested_minutes=1,cancelled_by='unified_heating.cancel_boost',watts_peak=peak,final_feedback='off',watts_final=st['watts'])
        print(json.dumps(result),flush=True)
        return result
    finally:
        if command_sent and not cancelled:
            try:action('cancel_boost',{'room':'utility'})
            except Exception:pass
        if command_sent and not end_confirmed:
            st=inspect(ip,mac)
            if st['on'] is not False:rpc(ip,'Switch.Set',id=0,on=False)
            print('Final relay readback',inspect(ip,mac),flush=True)
