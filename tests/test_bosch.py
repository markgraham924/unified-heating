import asyncio
from datetime import datetime, timedelta, timezone
import importlib.util
from pathlib import Path
from types import SimpleNamespace
import unittest

path = Path(__file__).resolve().parents[1] / "custom_components/unified_heating/bosch.py"
spec = importlib.util.spec_from_file_location("unified_bosch_tested", path)
bosch = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bosch)


class ThresholdTests(unittest.TestCase):
    def test_boundary(self):
        call = bosch.allow_room_call
        self.assertFalse(call(19.1, 20, solo_limited=True))
        self.assertTrue(call(19, 20, solo_limited=True))
        self.assertTrue(call(19.9, 20, solo_limited=True, already_admitted=True))
        self.assertFalse(call(20, 20, solo_limited=True, already_admitted=True))
        self.assertTrue(call(19.9, 20, solo_limited=True, other_water=True))
        self.assertTrue(call(19.9, 20, solo_limited=True, override=True))
        self.assertTrue(call(19.9, 20))
        for value in (None, float("nan"), "unknown", True):
            self.assertFalse(call(value, 20, override=True))


class TestAdapter(bosch.BoschAdapter):
    __test__ = False

    def __init__(self):
        self.clock = 0.0
        self.mode = "clock"
        self.writes = []
        self.program = 5
        super().__init__(SimpleNamespace(states={"climate.front_lounge_heating":
            SimpleNamespace(state="auto"), "climate.rear_bedroom_heating":
            SimpleNamespace(state="auto")}), enabled_zones=("front_room", "rear_bedroom"),
            proxy_commissioned=True)
        self._data = {}

    async def _save(self):
        pass

    def _endpoint(self, room):
        return self, "unit", bosch.ZONES[room][1]

    @property
    def bhc(self):
        return self

    async def async_request_refresh(self):
        pass

    async def async_set_zone_clock_override_temp_heating(self, gateway, field, value):
        self.writes.append(value)
        self.clock = value

    async def async_action_universal_get(self, gateway, path):
        result = dict(id=path.removeprefix("/resource"))
        if path.endswith("clockProgram"):
            return dict(result,value=8,used="true")
        if path.endswith("nextSetpoint"):
            return dict(result,value=5)
        if path.endswith("timeToNextSetpoint"):
            return dict(result,value=4,unitOfMeasure="mins")
        if path.endswith("userMode"):
            return dict(result, value=self.mode)
        if path.endswith("temperatureHeatingSetpoint"):
            return dict(result, value=self.program)
        return dict(result, value=self.clock, minValue=0, maxValue=30,
                    stepSize=0.5, writeable=1, unitOfMeasure="C")


class AdapterTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.a = TestAdapter()
        self.now = datetime.now(timezone.utc)
        self.a.hass.states["sensor.bosch_trv_rear_bedroom_next_scheduled_target"] = SimpleNamespace(
            state="5", last_reported=self.now)
        self.args = dict(now=self.now, expires_at=self.now+timedelta(minutes=7),
                         native_expiry=self.now+timedelta(minutes=40))

    async def set(self, room="front_room", value=17.0, **overrides):
        return await self.a.set_target(room, value, **(self.args | overrides))

    async def test_set_idempotent_expire(self):
        self.assertEqual(await self.set(), "applied")
        self.assertEqual(await self.set(), "unchanged")
        self.assertEqual(await self.a.expire(self.now + timedelta(minutes=8)),
                         {"front_room": "released"})
        self.assertEqual(self.a.writes, [17.0, 0.0])

    async def test_manual_change_precedence(self):
        await self.set()
        self.a.clock = 21
        self.assertEqual(await self.a.release("front_room", now=self.now), "operator_override")
        self.a.clock = 0
        self.assertEqual(await self.set(), "operator_override")
        self.assertEqual(self.a.writes, [17.0])

    async def test_external_override_untouched(self):
        self.a.clock = 15
        self.assertEqual(await self.set(), "operator_override")
        self.a.clock = 0
        self.a.mode = "manual"
        self.assertEqual(await self.set(), "manufacturer_manual_mode")
        self.assertFalse(self.a.writes)

    async def test_proxy_gate(self):
        self.assertEqual(await self.set("rear_bedroom"), "proxy_flow_unconfirmed")
        self.assertEqual(await self.set("rear_bedroom", flow_confirmed=True),
                         "proxy_native_timeout_unproven")
        short = dict(native_expiry=self.now+timedelta(minutes=5), flow_confirmed=True)
        self.a.program = 18
        self.assertEqual(await self.set("rear_bedroom", **short), "proxy_baseline_not_idle")
        self.a.program = 5
        self.assertEqual(await self.set("rear_bedroom", **short), "applied")
        self.assertEqual(await self.a.release("rear_bedroom", now=self.now), "released")

    async def test_disabled_and_bad_target(self):
        self.assertEqual(await self.set("front_bedroom"), "zone_not_commissioned")
        self.assertEqual(await self.set(value=15.1), "unsupported_target")
        self.assertEqual(await self.set(native_expiry=None), "missing_expiry")
        self.assertFalse(self.a.writes)


class CommissionTests(unittest.IsolatedAsyncioTestCase):
    def test_front_hold_is_always_small_and_down(self):
        f=bosch._front_test_target
        self.assertEqual(f(17.7,18),17)
        self.assertEqual(f(18,18),17)
        self.assertEqual(f(18.3,18),17)
        for actual,target in [(17,18),(19.1,18),(4.5,5),(None,18)]:
            self.assertIsNone(f(actual,target))

    async def test_refuses_while_burner_on_without_any_gateway_write(self):
        adapter=TestAdapter()
        ctrl=SimpleNamespace(g=lambda k:False, snapshot={"rooms":{}}, bosch=adapter,
                        paused=False,closed=False,away=False)
        h=SimpleNamespace(states={"binary_sensor.boiler_heatingactive":SimpleNamespace(state="on"),
            "binary_sensor.boiler_tapwateractive":SimpleNamespace(state="off"),
            "binary_sensor.boiler_burngas":SimpleNamespace(state="on")})
        self.assertEqual((await bosch.commission_front(h,ctrl))["reason"],"wait_for_natural_burner_off")
        self.assertEqual(adapter.writes,[])
        self.assertFalse(ctrl._front_test_active)


    async def test_full_front_commission_and_rejection(self):
        from unittest.mock import patch, AsyncMock
        class TrialAdapter(TestAdapter):
            async def native_schedules(self, now):
                return {"front_room":18}
            async def async_action_universal_get(self, gateway,path):
                v=None
                if path.endswith("/temperatureActual"):v=17.8
                if path.endswith("/temperatureHeatingSetpoint"):v=18
                if path.endswith("/status"):
                    v="heat request" if "/zn2/" in path and self.clock==0 else "idle"
                if path.endswith("/timeToNextSetpoint"):
                    return dict(id=path.removeprefix("/resource"),value=356,unitOfMeasure="mins")
                if v is not None: return dict(id=path.removeprefix("/resource"),value=v)
                return await super().async_action_universal_get(gateway,path)
        adapter=TrialAdapter()
        adapter.enabled_zones=frozenset()
        ctrl=SimpleNamespace(g=lambda k:False, snapshot={"rooms":{}}, bosch=adapter,
                        paused=False,closed=False,away=False)
        h=SimpleNamespace(states={f"binary_sensor.boiler_{k}":SimpleNamespace(state="off")
                                 for k in ("heatingactive","tapwateractive","burngas")})
        with patch.object(bosch.asyncio,"sleep",new=AsyncMock()):
            result=await bosch.commission_front(h,ctrl)
        self.assertEqual(result["verified"],True)
        self.assertEqual(adapter.writes,[17,0])
        self.assertEqual(adapter.enabled_zones,frozenset())
        self.assertEqual(result["override_after"],[0,0])
        ctrl.paused=True
        result=await bosch.commission_front(h,ctrl)
        self.assertEqual(result["reason"],"policy_not_eligible")
        self.assertEqual(adapter.writes,[17,0])

    async def test_idle_commission_and_release(self):
        from unittest.mock import patch, AsyncMock
        class IdleAdapter(TestAdapter):
            async def async_action_universal_get(self,gateway,path):
                v=None
                if path.endswith("/temperatureActual"):v=18.7
                if path.endswith("/temperatureHeatingSetpoint"):v=18
                if path.endswith("/status"):v="idle"
                if v is not None:return dict(id=path.removeprefix("/resource"),value=v)
                return await super().async_action_universal_get(gateway,path)
        adapter=IdleAdapter()
        adapter.enabled_zones=frozenset()
        adapter.hass.states["climate.front_bedroom_heating"]=SimpleNamespace(state="auto")
        ctrl=SimpleNamespace(g=lambda k:False,snapshot={"rooms":{}},bosch=adapter,
                            paused=False,closed=False,away=False)
        with patch.object(bosch.asyncio,"sleep",new=AsyncMock()):
            r=await bosch.commission_bosch_idle(adapter.hass,ctrl,"front_bedroom")
        self.assertTrue(r["verified"])
        self.assertEqual(r["programme_after"],18)
        self.assertEqual(adapter.writes,[17.5,0])
        self.assertFalse(adapter.enabled_zones)


class ProxyWorkflowTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        from contextlib import ExitStack
        from copy import deepcopy
        from unittest.mock import patch
        from types import ModuleType
        import sys
        self.stack=ExitStack()
        self.addCleanup(self.stack.close)
        self.clock=datetime(2026,12,8,12,10,tzinfo=timezone.utc)
        sim=self
        saved={}
        self.saved=saved
        class S:
            def __init__(self,hass,v,key):self.key=key
            async def async_save(self,data):saved[self.key]=deepcopy(data)
            async def async_load(self):return deepcopy(saved.get(self.key))
            async def async_remove(self):saved.pop(self.key,None)
        self.stack.enter_context(patch.dict(sys.modules,{'homeassistant.helpers.storage':SimpleNamespace(Store=S)}))
        class D(datetime):
            @classmethod
            def now(cls,tz=None):return sim.clock
        self.stack.enter_context(patch.object(bosch,'datetime',D))
        async def sleep(s):sim.clock+=timedelta(seconds=s)
        self.stack.enter_context(patch.object(bosch.asyncio,"sleep",sleep))
        self.gate=False
        self.mode="manual"
        self.manual_target=5
        self.week=[dict(d="Tu",t=0,Th=14.0,name=0)]
        self.original=deepcopy(self.week)
        self.writes=[]
        self.ov=0
        self.limited=True
        self.external=False
        self.window="closed"
        self.last_set=None
        class Adapter:
            def _endpoint(self,room):return (self,'unit',bosch.ZONES[room][1])
            @property
            def bhc(self):return self
            async def async_action_universal_put(self,gw,path,val):
                if path.endswith("/week"):sim.week=deepcopy(val);sim.writes.append("week")
                elif path.endswith("/userMode"):sim.mode=val;sim.writes.append(val)
                else:raise AssertionError(path)
            async def async_action_universal_get(self,gw,path):
                if path.endswith("/week"):
                    return dict(id='/programs/pg10/week',type='weekProgram',writeable=1,value=sim.week)
                if path=="/resource/zones":
                    return {"references":[{"id":f"/zones/zn{i}"} for i in range(1,5)]}
                raise AssertionError(path)
            async def _write(self,ep,val):
                sim.ov=val
                sim.last_set=sim.clock
                sim.writes.append(val)
            def _timing(self):
                local=sim.clock
                minute=local.hour*60+local.minute
                today=sorted((r for r in sim.week if r["d"]=="Tu"),key=lambda r:r["t"])
                current=next((r for r in reversed(today) if r["t"]<=minute),{"Th":5,"t":0})
                nxt=next((r for r in today if r["t"]>minute),{"Th":5,"t":1440})
                if sim.limited and sim.last_set and sim.ov and current["t"]>sim.last_set.hour*60+sim.last_set.minute:
                    sim.ov=0
                return current["Th"],nxt["Th"],nxt["t"]-minute
            async def _node(self,ep,leaf):
                cur,nxt,remain=self._timing()
                d={"openWindowDetection/status":sim.window,"clockProgram": 10 if ep[2]=="zn4" else 8,
                   "userMode":sim.mode,"manualTemperatureHeating":sim.manual_target,
                   "temperatureHeatingSetpoint":cur,"nextSetpoint":nxt,
                   "timeToNextSetpoint":remain,"temperatureActual":22,
                   "status":"heat request" if (ep[2]=="zn4" and sim.ov>22) or
                             (ep[2]=="zn2" and sim.external) else "idle"}
                return {"value":d[leaf],"unitOfMeasure":"mins" if leaf=="timeToNextSetpoint" else "C"}
            async def _override(self,ep):
                self._timing()
                return {"value":sim.ov}
        self.a=Adapter()
        class States:
            def get(self,e):
                if e=="sensor.boiler_curflowtemp":return SimpleNamespace(state="36.0",last_reported=sim.clock)
                if e.endswith("tapwateractive"):return SimpleNamespace(state="off")
                return SimpleNamespace(state="on" if sim.ov>22 else "off")
        self.h=SimpleNamespace(config=SimpleNamespace(time_zone="UTC"),states=States())
        self.c=SimpleNamespace(bosch=self.a,g=lambda k:self.gate,closed=False,paused=False,
                               away=False,snapshot={"ok":True})

    async def test_slow_native_zone_and_delayed_boiler_ignition(self):
        from unittest.mock import patch
        snapshot=bosch._idle_snapshot
        async def delayed(hass,adapter):
            frame=await snapshot(hass,adapter)
            if self.ov>22:
                age=(self.clock-self.last_set).total_seconds()
                if age<270:frame["rear_bedroom"]="idle"
                if age<610:frame.update(ch="off",flame="off")
            return frame
        with patch.object(bosch,"_idle_snapshot",delayed):
            result=await bosch.commission_proxy(self.h,self.c,open_rails_confirmed=True)
        self.assertTrue(result["verified"],result)
        self.assertGreaterEqual(result["head_call_delay_s"],270)
        self.assertGreaterEqual(result["flame_delay_s"],610)
        self.assertEqual(self.original,self.week)
        self.assertEqual(self.ov,0)

    async def test_programme_readback_waits_without_rewriting(self):
        from unittest.mock import AsyncMock, patch
        previous=[dict(d="Tu",t=0,Th=15.0)]
        desired=[dict(d="Tu",t=0,Th=5.0)]
        read=AsyncMock(side_effect=[previous,previous,desired])
        with patch.object(bosch,"_week_io",read):
            await bosch._write_week_and_verify(("coord","gateway","zn4"),desired,previous)
        self.assertEqual(read.await_count,3)
        self.assertEqual(len(read.await_args_list[0].args),2)
        self.assertTrue(all(len(c.args)==1 for c in read.await_args_list[1:]))

    async def test_running_proxy_survives_brief_telemetry_gap(self):
        from unittest.mock import patch
        self.assertTrue((await bosch.commission_proxy(self.h,self.c,open_rails_confirmed=True))["verified"])
        self.gate=True
        self.assertEqual(await bosch.runtime_proxy(self.h,self.c,demand=True,flow_confirmed=True,now=self.clock),"proxy_requested")
        snapshot=bosch._idle_snapshot
        async def missing(hass,a):
            data=await snapshot(hass,a)
            data["boiler_feed_recent"]=False
            return data
        with patch.object(bosch,"_idle_snapshot",missing):
            self.clock+=timedelta(seconds=31)
            self.assertEqual(await bosch.runtime_proxy(self.h,self.c,demand=True,flow_confirmed=True,now=self.clock),"proxy_waiting_for_fresh_boiler_telemetry")
            self.assertGreater(self.ov,22)
            self.clock+=timedelta(seconds=121)
            self.assertEqual(await bosch.runtime_proxy(self.h,self.c,demand=True,flow_confirmed=True,now=self.clock),"proxy_yielded")
        self.assertEqual(self.c.proxy_event["reason"],"boiler_telemetry_timeout")
        self.assertEqual(self.week,self.original)

    async def test_runtime_preserves_existing_five_and_a_half_degree_idle_target(self):
        self.assertTrue((await bosch.commission_proxy(self.h,self.c,open_rails_confirmed=True))["verified"])
        self.gate=True
        self.manual_target=5.5
        self.assertEqual(await bosch.runtime_proxy(self.h,self.c,demand=True,flow_confirmed=True,now=self.clock),"proxy_requested")
        self.assertEqual(await bosch.runtime_proxy(self.h,self.c,demand=False,flow_confirmed=False,now=self.clock),"proxy_released")
        self.assertEqual(self.manual_target,5.5)
        self.assertEqual(self.mode,"manual")
        self.assertEqual(self.week,self.original)

    async def test_front_isolation_release_on_failure(self):
        from unittest.mock import AsyncMock, patch
        import asyncio
        self.c.g=lambda k:k=="front_room"
        self.c.lock=asyncio.Lock()
        self.c.front=0
        self.c.native_exp=lambda room,start:start+timedelta(hours=1)
        self.a.native_schedules=AsyncMock(return_value={"front_room":18})
        self.a.set_target=AsyncMock(return_value="applied")
        self.a.release=AsyncMock(return_value="released")
        with patch.object(bosch,"commission_proxy",AsyncMock(side_effect=RuntimeError("offline"))):
            with self.assertRaises(RuntimeError):
                await bosch.isolated_proxy_test(self.h,self.c,open_rails_confirmed=True)
        self.a.release.assert_awaited_once()
        cmd=self.a.set_target.await_args
        self.assertEqual(cmd.args,("front_room",15))
        self.assertLess(cmd.kwargs["expires_at"]-cmd.kwargs["now"],timedelta(minutes=30))
        self.assertFalse(self.c._front_isolation_active)

    async def test_native_expiry_and_complete_proxy_transaction(self):
        result=await bosch.commission_proxy(self.h,self.c,open_rails_confirmed=True)
        self.assertTrue(result["verified"],result)
        self.assertEqual(self.original,self.week)
        self.assertEqual(self.mode,"manual")
        self.assertEqual(self.ov,0)
        self.assertTrue(self.saved["unified_heating.proxy_proof"]["restored"])
        self.assertEqual(self.writes.count(24),1)
        self.gate=True
        self.assertEqual(await bosch.runtime_proxy(self.h,self.c,demand=True,flow_confirmed=True,now=self.clock),"proxy_requested")
        during=list(self.writes)
        self.assertEqual(await bosch.runtime_proxy(self.h,self.c,demand=True,flow_confirmed=True,now=self.clock),"proxy_requested")
        self.assertEqual(during,self.writes)
        self.assertFalse(any(r["Th"]>5.5 for r in self.week))
        self.assertEqual(await bosch.runtime_proxy(self.h,self.c,demand=False,flow_confirmed=False,now=self.clock),"proxy_released")
        self.assertEqual(self.mode,"manual")
        self.assertEqual(self.week,self.original)
        self.assertEqual(self.ov,0)
        self.assertEqual(await bosch.runtime_proxy(self.h,self.c,demand=True,flow_confirmed=True,now=self.clock),"proxy_cooldown")

    async def test_no_real_call_if_device_has_no_native_expiry(self):
        self.limited=False
        result=await bosch.commission_proxy(self.h,self.c,open_rails_confirmed=True)
        self.assertFalse(result["verified"])
        self.assertEqual(result["reason"],"native_override_expiry_not_observed")
        self.assertEqual(self.original,self.week)
        self.assertEqual(self.mode,"manual")
        self.assertGreater(len(self.writes),0)
        self.assertNotIn(24,self.writes)
        self.assertNotIn("unified_heating.proxy_proof",self.saved)

    async def test_coincident_request_and_manual_records_cannot_enable_test(self):
        self.external=True
        r=await bosch.commission_proxy(self.h,self.c,open_rails_confirmed=True)
        self.assertEqual(r["reason"],"existing_central_heat_or_DHW_demand")
        self.assertFalse(self.writes)
        self.gate=True
        self.assertEqual(await bosch.runtime_proxy(self.h,self.c,demand=True,flow_confirmed=True,now=self.clock),"proxy_proof_missing")
        self.assertFalse(self.writes)



    async def test_recovery_after_disconnect_leaves_entire_week_idle_and_restores(self):
        result=await bosch.commission_proxy(self.h,self.c,open_rails_confirmed=True)
        self.assertTrue(result["verified"])
        self.gate=True
        await bosch.runtime_proxy(self.h,self.c,demand=True,flow_confirmed=True,now=self.clock)
        self.assertEqual(self.ov,24)
        self.clock+=timedelta(minutes=16)
        self.assertEqual((await self.a._override(self.a._endpoint(bosch.PROXY)))["value"],0)
        self.assertTrue(all(r["Th"]<=5.5 for r in self.week))
        new=SimpleNamespace(bosch=self.a)
        r=await bosch.recover_proxy_trial(self.h,new)
        self.assertTrue(r["restored"])
        self.assertEqual(self.mode,"manual")
        self.assertEqual(self.week,self.original)
        self.assertNotIn(bosch._PROXY_STORE,self.saved)

    async def test_external_week_never_overwritten_during_recovery(self):
        self.saved[bosch._PROXY_STORE]=dict(original=self.original,temporary=[])
        self.week=[{"d":"Tu","t":0,"Th":19,"name":0}]
        with self.assertRaises(ValueError):
            await bosch.recover_proxy_trial(self.h,self.c)
        self.assertEqual(self.week[0]["Th"],19)
        self.assertFalse(self.writes)



    async def test_direct_ems_only_with_agreeing_flags_and_valid_native_window(self):
        from types import SimpleNamespace
        from unittest.mock import AsyncMock
        import time
        # Leave the MQTT boiler flow change stale while flags still agree.
        original=self.h.states
        class Stale:
            def get(inner,e):
                if e=="sensor.boiler_curflowtemp":return SimpleNamespace(state="35",last_reported=self.clock-timedelta(days=1))
                return original.get(e)
        self.h.states=Stale()
        self.a.telemetry=SimpleNamespace(read=AsyncMock(return_value=SimpleNamespace(
            ch=False,dhw=False,flame=False,flow_c=35.0,bus_counter=100,
            sample_monotonic=time.monotonic())))
        snap=await bosch._idle_snapshot(self.h,self.a)
        self.assertTrue(bosch._all_quiet(snap))
        self.assertEqual(snap["boiler_feed_source"],"ems_validated_bus")
        self.a.telemetry.read.return_value.flame=True
        self.assertEqual((await bosch._idle_snapshot(self.h,self.a))["boiler_feed_source"],"ems_state_conflict")
        self.a.telemetry.read.return_value.flame=False
        self.a.telemetry.read.return_value.sample_monotonic-=31
        self.assertFalse(bosch._all_quiet(await bosch._idle_snapshot(self.h,self.a)))
        self.a.telemetry.read.return_value.sample_monotonic=time.monotonic()
        self.window="open"
        self.assertFalse(bosch._all_quiet(await bosch._idle_snapshot(self.h,self.a)))
        r=await bosch.commission_proxy(self.h,self.c,open_rails_confirmed=True)
        self.assertFalse(r["verified"])
        self.assertFalse(self.writes)

    async def test_window_opens_during_runtime_preserves_native_protection(self):
        await bosch.commission_proxy(self.h,self.c,open_rails_confirmed=True)
        self.gate=True
        await bosch.runtime_proxy(self.h,self.c,demand=True,flow_confirmed=True,now=self.clock)
        self.window="open"
        self.ov=12
        before=list(self.writes)
        self.clock+=timedelta(seconds=31)
        r=await bosch.runtime_proxy(self.h,self.c,demand=True,flow_confirmed=True,now=self.clock)
        self.assertEqual(r,"waiting_for_native_window_to_close")
        self.assertEqual(self.writes,before)
        self.assertEqual(self.ov,12)
        self.clock+=timedelta(minutes=16)
        self.window="closed"
        self.assertEqual((await self.a._override(self.a._endpoint(bosch.PROXY)))["value"],0)
        r=await bosch.runtime_proxy(self.h,self.c,demand=False,flow_confirmed=False,now=self.clock)
        self.assertEqual(r,"proxy_released")
        self.assertEqual(self.week,self.original)

class ScheduleTests(unittest.IsolatedAsyncioTestCase):
    def test_prior_week_carry_and_midnight(self):
        rows=[dict(d="Su",t=1300,Th=16),dict(d="Mo",t=360,Th=18)]
        now=datetime(2026,12,7,0,5,tzinfo=timezone.utc)
        t,until,start=bosch._programme_point(rows,now)
        self.assertEqual(t,16)
        self.assertEqual(until,now.replace(hour=6,minute=0))
        self.assertEqual(start.date().isoformat(),"2026-12-06")
        self.assertEqual(bosch._programme_point(rows,until)[0],18)
        with self.assertRaises(ValueError):
            bosch._programme_point(rows+[dict(d="Mo",t=360,Th=19)],now)

    async def test_effective_echo_never_becomes_programme_and_profiles_change(self):
        now=datetime(2026,12,8,12,0,tzinfo=timezone.utc)
        class ScheduleAdapter(TestAdapter):
            def __init__(self):
                super().__init__()
                self.hass.config=SimpleNamespace(time_zone="UTC")
                self.pg=8
                self.week_reads=0
                self.profile_reads=0
                for k,(entity,_) in bosch.ZONES.items():
                    self.hass.states[entity]=SimpleNamespace(state="auto",last_reported=now,
                        attributes=dict(clock_override_active=True,scheduled_temperature=17))
            async def async_action_universal_get(self,gw,path):
                if path.endswith("clockProgram"):
                    self.profile_reads+=1
                    return {"id":path.removeprefix("/resource"),"value":self.pg,"used":"true"}
                if path.endswith("/week"):
                    self.week_reads+=1
                    return {"id":path.removeprefix("/resource"),"type":"weekProgram","value":[
                        dict(d="Tu",t=0,Th=18 if "pg8/" in path else 19),
                        dict(d="Tu",t=1080,Th=16)]}
                return await super().async_action_universal_get(gw,path)
        a=ScheduleAdapter()
        result=await a.native_schedules(now)
        self.assertEqual(set(result.values()),{18})
        self.assertEqual((a.week_reads,a.profile_reads),(1,3))
        a._data["front_room"]={"baseline":18.5,"programme":8,"week_target":18,"native":now.timestamp()+3600}
        self.assertEqual((await a.native_schedules(now+timedelta(seconds=40)))["front_room"],18.5)
        self.assertEqual((a.week_reads,a.profile_reads),(1,3))
        a.pg=9
        result=await a.native_schedules(now+timedelta(seconds=125))
        self.assertEqual(set(result.values()),{19})
        a.hass.states["climate.living_room_heating"].state="heat"
        result=await a.native_schedules(now.replace(hour=18))
        self.assertIsNone(result["dining_room"])
        self.assertEqual(result["front_room"],16)
