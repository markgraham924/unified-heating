from math import radians, cos, sin, sqrt, asin

BOSCH = ("dining_room", "front_room", "front_bedroom")

def kitchen_circulation_is_warm(flow_c, pump, dhw, direct, running=False):
    """Use pump overrun as soon as the supply is warm enough for useful heat."""
    return (direct is not None and direct.dhw is False and dhw=="off" and pump=="on"
            and flow_c is not None and (22 if running else 25)<=flow_c<=85)

def confirmed_ch(mqtt_fresh, mqtt_state, direct):
    if direct is None:return mqtt_fresh
    if direct.ch or mqtt_state=="on":return True
    if mqtt_state=="off" and not (direct.flame and not direct.dhw):return False
    return None
LINKS = {"kitchen": ("dining_room", 1), "front_ensuite": ("front_bedroom", 0),
         "rear_ensuite": ("disabled", 0), "utility": ("disabled", 0)}
FIXED_TARGETS = {"rear_ensuite": 18, "utility": 16}
AWAY_DISTANCE_MILES = 2
METRES_PER_MILE = 1609.344

def kitchen_boost_target(target):
    return min(30, target + 3) if target is not None else None

def distance_m(a, b, c, d):
    return 12742000 * asin(min(1, sqrt(sin(radians(c-a)/2)**2 + cos(radians(a))*cos(radians(c))*sin(radians(d-b)/2)**2)))

def presence(now, previous, away, people, *, distance_miles=AWAY_DISTANCE_MILES):
    clocks = dict(previous)
    for key,(home, distance) in people.items():
        if home is not False:
            clocks.pop(key,None)
        else:
            clocks.setdefault(key,now)
    if any(home is True for home,_ in people.values()):
        away=False
    elif len(people)==2 and all(home is False and dist is not None and dist>distance_miles*METRES_PER_MILE
            and now-clocks.get(key,now)>1800 for key,(home,dist) in people.items()):
        away=True
    return clocks,away

def rooms(temps,schedule,native,options,cap,override,latched,electric_ok):
    out={}
    fixed_utility=options.get("utility_link",LINKS["utility"][0])=="disabled"
    for key in (*BOSCH,*LINKS):
        source,offset=(key,0) if key in BOSCH else (options.get(key+'_link',LINKS[key][0]),options.get(key+'_offset',LINKS[key][1]))
        base=schedule.get(source)
        target=min(30,max(5,base+offset)) if base is not None else None
        if source=="disabled" and key in FIXED_TARGETS:
            target=options.get(key+"_target",FIXED_TARGETS[key])
        air=temps.get(key)
        eff=min(16,target) if cap and target is not None else target
        diff=round(eff-air,3) if eff is not None and air is not None else None
        out[key]=dict(temperature=air,scheduled=target,target=eff,deficit=diff,demand=False,
             reason='No comfort shortfall' if diff is not None else 'No valid room target or temperature')
    independent=set()
    for k,v in out.items():
        d=v['deficit']
        if d is None: continue
        if k in BOSCH and k!='front_room':
            admitted=native.get(k) is True and (not cap or d>0)
        elif k in ('front_room','rear_ensuite'):
            admitted=d>0 and (d>=1 or k in latched or (k=='front_room' and override)) and not electric_ok.get(k)
        elif k=="utility" and fixed_utility:
            admitted=False
        else:
            admitted=d>0 and not electric_ok.get(k)
        if admitted: independent.add(k)
    for k,v in out.items():
        d=v['deficit']
        if d is None: continue
        if k in independent or (k in ('front_room','rear_ensuite') and d>0 and independent-{k}):
            v.update(demand=True,reason='Water heat request' if k in independent else 'Shared water heat')
        elif d>0 and electric_ok.get(k): v['reason']='Eligible electric heat'
        elif k=="utility" and fixed_utility and d>0: v['reason']='Waiting for a confirmed cheap slot'
        elif k in ('front_room','rear_ensuite') and (0<d<1 or k=='front_room' and d<=0 and native.get(k) is True and not override) and not independent-{k}:
            v['reason']='Solo start held below 1 C deficit'
    return out,independent
