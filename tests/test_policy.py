import importlib.util
from pathlib import Path
p=Path(__file__).resolve().parents[1]/'custom_components/unified_heating/policy.py'
spec=importlib.util.spec_from_file_location('tested_heating_policy',p)
m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)

def test_presence():
    a,b=m.presence(100,{},False,{'m':(False,5000),'r':(False,6000)})
    for t,d in [(1900,6000),(1901,3218.688),(1901,None)]:
        assert not m.presence(t,a,b,{'m':(False,5000),'r':(False,d)})[1]
    assert m.presence(1901,a,b,{'m':(False,5000),'r':(False,6000)})[1]
    assert m.presence(1901,a,b,{'m':(False,3300),'r':(False,3400)})[1]
    assert not m.presence(1901,a,b,{'m':(False,3300),'r':(False,3400)},distance_miles=3)[1]
    assert not m.presence(1902,a,True,{'m':(True,None),'r':(False,6000)})[1]
    assert m.presence(1902,a,True,{'m':(None,None),'r':(False,6000)})[1]
def run(a=19.1,b=17.1,k=22,**kw):
    return m.rooms({'front_room':a,'rear_ensuite':b,'kitchen':k},dict.fromkeys(m.BOSCH,20),{}, {}, kw.get('cap',False),kw.get('override',False),kw.get('latched',set()),kw.get('electric',{}))
def test_threshold_and_shared():
    assert not run()[1]
    assert run(a=19)[1]=={'front_room'}
    assert run(b=17)[1]=={'rear_ensuite'}
    assert run(a=19)[0]['rear_ensuite']['demand']
    assert run(override=True)[1]=={'front_room'}
    assert run(latched={'rear_ensuite'})[1]=={'rear_ensuite'}
    assert run(k=19)[1]=={'kitchen'}
    assert not run(k=19,electric={'kitchen':True})[1]
def test_away():
    assert run(k=19,cap=True)[0]['kitchen']['target']==16
    assert run(cap=True)[0]['rear_ensuite']['target']==16

def test_kitchen_boost_target_does_not_change_water_demand():
    view, requests = m.rooms({"kitchen":18.1},{"dining_room":18},{},
                             {"kitchen_offset":0},False,False,set(),{})
    assert view["kitchen"]["target"] == 18
    assert m.kitchen_boost_target(view["kitchen"]["target"]) == 21
    assert "kitchen" not in requests
    assert m.kitchen_boost_target(28) == 30
    assert m.kitchen_boost_target(None) is None

def test_rear_ensuite_has_its_own_target():
    for dining_target in (16, 20):
        out, _ = m.rooms({"rear_ensuite":18.2},{"dining_room":dining_target},{},{},False,False,set(),{})
        assert out["rear_ensuite"]["target"]==18
        assert out["dining_room"]["target"]==dining_target
    out, _ = m.rooms({},{"dining_room":16},{},{"rear_ensuite_link":"dining_room"},False,False,set(),{})
    assert out["rear_ensuite"]["target"]==16

def test_utility_fixed_heat_target_without_boiler_demand():
    args=({'utility':15},{},{},{},False,False,set(),{})
    out,ind=m.rooms(*args)
    assert out['utility']['target']==16
    assert 'utility' not in ind
    assert out['utility']['reason']=='Waiting for a confirmed cheap slot'
    out,ind=m.rooms(*args[:-1],{'utility':True})
    assert out['utility']['reason']=='Eligible electric heat'
    assert 'utility' not in ind

def test_native_call_at_target():
    out,ind=m.rooms({'front_room':20},{'front_room':20},{'front_room':True},{},False,False,set(),{})
    assert not ind and 'Solo start held' in out['front_room']['reason']

def test_direct_boiler_readback():
    from types import SimpleNamespace
    idle=SimpleNamespace(ch=False,flame=False,dhw=False)
    assert m.confirmed_ch(None,'off',idle) is False
    assert m.confirmed_ch(None,'on',idle) is True
    assert m.confirmed_ch(None,'unknown',idle) is None
    assert m.confirmed_ch(None,'off',None) is None
    idle.flame=True
    assert m.confirmed_ch(None,'off',idle) is None
    idle.dhw=True
    assert m.confirmed_ch(None,'off',idle) is False

def test_kitchen_overrun_temperature_boundaries():
    from types import SimpleNamespace
    sample=SimpleNamespace(dhw=False,ch=False)
    assert m.kitchen_circulation_is_warm(25,"on","off",sample)
    assert not m.kitchen_circulation_is_warm(24.9,"on","off",sample)
    assert m.kitchen_circulation_is_warm(22,"on","off",sample,running=True)
    assert not m.kitchen_circulation_is_warm(21.9,"on","off",sample,running=True)
    assert not m.kitchen_circulation_is_warm(35,"off","off",sample)
    assert not m.kitchen_circulation_is_warm(35,"on","on",sample)
    assert not m.kitchen_circulation_is_warm(35,"on","off",None)
