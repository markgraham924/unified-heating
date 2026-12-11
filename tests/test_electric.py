import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock
from pathlib import Path
import sys

from types import ModuleType
pkg = ModuleType("tested_heating_electric")
pkg.__path__ = [str(Path(__file__).resolve().parents[1] / "custom_components/unified_heating")]
sys.modules[pkg.__name__] = pkg
from tested_heating_electric.electric import (
    ElectricFault, ElectricJobs, RAILS, RelayState, TowelRelay, decide_electric, decide_kitchen_electric
)
from tested_heating_electric.kitchen import GuardedKitchen
from tested_heating_electric.sonoff import SonoffValve, MODE, TARGET, DURATION, CAL, FAULT, WINDOW

class Decisions(unittest.TestCase):
    def test_towel(self):
        args=dict(need=False,boost=True,cheap=False,heating_demand=False,telemetry_ok=True)
        self.assertTrue(decide_electric(**args)[0])
        for change in ({"heating_demand":None},{"heating_demand":True},{"telemetry_ok":False},{"inhibited":True},{"boost":False}):
            self.assertFalse(decide_electric(**(args|change))[0])
        self.assertTrue(decide_electric(**(args|{"boost":False,"cheap":True,"need":True}))[0])
    def test_comfort_and_summer_drying_are_independent(self):
        comfort=dict(need=False,boost=False,cheap=True,comfort=True,heating_demand=True,telemetry_ok=True)
        self.assertEqual(decide_electric(**comfort),(True,"Cheap-rate room heating"))
        self.assertFalse(decide_electric(**(comfort|{"cheap":False}))[0])
        self.assertFalse(decide_electric(**(comfort|{"telemetry_ok":False}))[0])
        self.assertTrue(decide_electric(**(comfort|{"heating_demand":None}))[0])
        drying=comfort|{"need":True,"comfort":False,"heating_demand":False}
        self.assertTrue(decide_electric(**drying)[0])
        self.assertFalse(decide_electric(**(drying|{"heating_demand":True}))[0])
        self.assertFalse(decide_electric(**(drying|{"cheap":False}))[0])
    def test_jobs(self):
        clock=[10]
        j=ElectricJobs(lambda:clock[0]); j.start_boost("front_ensuite",1,heating_demand=False)
        clock[0]+=20
        self.assertEqual(j.start_boost("front_ensuite",30,heating_demand=False),40)
        j.start_boost("kitchen",2); j.start_drying("utility",lifetime_seconds=1800,heating_demand=False)
        j.central_heating_requested()
        self.assertEqual(j.boost_remaining("front_ensuite"),0)
        self.assertEqual(j.dry_remaining("utility"),0)
        self.assertEqual(j.boost_remaining("kitchen"),120)
        self.assertEqual(ElectricJobs().boost_remaining("kitchen"),0)
        with self.assertRaises(ValueError):j.start_boost("kitchen",31)
        with self.assertRaises(ElectricFault):j.start_boost("utility",5,heating_demand=None)
    def test_kitchen(self):
        args=dict(below_target=True,boost=True,cheap=False,water_available=False,commissioned=True,local_permit=True)
        self.assertTrue(decide_kitchen_electric(**args)[0])
        for change in ({"water_available":True},{"below_target":False},{"local_permit":None},{"commissioned":False}):
            self.assertFalse(decide_kitchen_electric(**(args|change))[0])

class Relays(unittest.IsolatedAsyncioTestCase):
    async def test_identity_and_safety(self):
        r=TowelRelay(None,*RAILS["utility"])
        r._rpc=AsyncMock(return_value={"mac":"other"})
        with self.assertRaises(ElectricFault):await r.set_lease(45)
        self.assertEqual(r._rpc.await_count,1)
        for cfg in (False,True):
            r.inspect=AsyncMock(return_value=RelayState(cfg,None,None,cfg))
            with self.assertRaises(ElectricFault):await r.set_lease(45)
        for seconds in (0,61,2.2,True):
            with self.assertRaises(ValueError):await r.set_lease(seconds)
    async def test_start_renew_manual_off(self):
        r=TowelRelay(None,*RAILS["utility"])
        off=RelayState(False,0,None,True); on=RelayState(True,300,None,True)
        r.inspect=AsyncMock(side_effect=[off,on,on,on,off]);r._rpc=AsyncMock(return_value={})
        await r.set_lease(45);await r.set_lease(31)
        with self.assertRaises(ElectricFault):await r.set_lease(30)
        self.assertEqual(r._rpc.await_count,2)
        self.assertEqual(r._rpc.await_args_list[1].kwargs["toggle_after"],31)
    async def test_expired_tariff_cannot_issue_relay_command(self):
        r=TowelRelay(None,*RAILS["utility"])
        r.inspect=AsyncMock(return_value=RelayState(False,0,None,True))
        r._rpc=AsyncMock()
        self.assertIsNone(await r.set_lease(60,until=0))
        r._rpc.assert_not_awaited()
    async def test_kitchen_no_bypass(self):
        g=GuardedKitchen(None,True)
        with self.assertRaises(ElectricFault):await g.request("electric",45,18)
        ctrl=AsyncMock(); ctrl.verify_local_guard.return_value=True
        g=GuardedKitchen(None,True,guarded_controller=ctrl)
        await g.request("water",45,18)
        ctrl.request_lease.assert_awaited_once_with("water",45,18)
        await g.stop(); ctrl.cancel_and_verify.assert_awaited_once()
    async def test_valve_timer(self):
        vals={MODE:"disabled",DURATION:"5",TARGET:"18",CAL:"success",FAULT:"none",WINDOW:"off"}
        ha=SimpleNamespace(states=SimpleNamespace(get=lambda key:SimpleNamespace(state=str(vals[key]))))
        async def apply(domain,svc,data,blocking):
            vals[data["entity_id"]] = data.get("value",data.get("option"))
        ha.services=SimpleNamespace(async_call=AsyncMock(side_effect=apply))
        s=SonoffValve(ha)
        with self.assertRaises(ElectricFault):await s.request(17.5,4)
        s.commissioned=True
        await s.request(17.5,4)
        self.assertEqual([a.args[2]["entity_id"] for a in ha.services.async_call.await_args_list],[DURATION,TARGET,MODE])
        await s.request(17.5,4)
        self.assertEqual(ha.services.async_call.await_count,3)
        await s.release()
        self.assertEqual(vals[MODE],"disabled")
        await s.request(20,5);vals[TARGET]=16
        await s.release();self.assertEqual(vals[MODE],"timer")


    async def test_direct_valve_without_mqtt_reload(self):
        from tested_heating_electric.valve_mqtt import MODE_KEY,DURATION_KEY,TARGET_KEY
        states={CAL:"success",FAULT:"none",WINDOW:"off"}
        ha=SimpleNamespace(states=SimpleNamespace(get=lambda k:SimpleNamespace(state=states[k]) if k in states else None))
        fields={MODE_KEY:"disabled",DURATION_KEY:5,TARGET_KEY:30,"fault_status":"none","open_window_detected":False}
        t=AsyncMock()
        def snapshot(*, expected=None):
            if expected is not None:
                self.assertEqual({k:fields[k] for k in expected},expected)
            return dict(fields)
        t.snapshot.side_effect=snapshot
        t.set.side_effect=lambda new:fields.update(new)
        v=SonoffValve(ha,True,transport=t)
        await v.request(15,1)
        self.assertEqual([args[0] for args, _ in t.set.await_args_list],
                         [{DURATION_KEY:1,TARGET_KEY:15},{MODE_KEY:"timer"}])
        await v.request(15,1);self.assertEqual(t.set.await_count,2)
        await v.release();self.assertEqual(fields[MODE_KEY],"disabled")
        await v.request(16,5);fields[TARGET_KEY]=17
        await v.release();self.assertEqual(fields[MODE_KEY],"timer")

    async def test_guard_transport_contract(self):
        from tested_heating_electric.kitchen import KitchenGuardTransport, GUARD_TOPIC
        with self.assertRaises(ValueError):
            KitchenGuardTransport(None,"shellies/fan/raw")
        c=KitchenGuardTransport(None,GUARD_TOPIC)
        flags=("commissioned","independent_guard","watchdog","fan_feedback_valid","pipe_inputs_valid",
               "overrun_available","local_lease_enforced")
        healthy={k:True for k in flags}|{"fault_latched":False,"lease_limit_s":60}
        c._exchange=AsyncMock(return_value=healthy);self.assertTrue(await c.verify_local_guard())
        for key in flags:
            c._exchange.return_value=healthy|{key:False};self.assertFalse(await c.verify_local_guard())
        c._exchange.return_value={"mode":"water","target_c":18,"remaining_s":55,"local_permit":True,"fault_latched":False}
        with self.assertRaises(ElectricFault):await c.request_lease("water",30,18)
        await c.request_lease("water",60,18)
        c._exchange.return_value={"element_on":False,"element_watts":283,"remaining_s":0}
        with self.assertRaises(ElectricFault):await c.cancel_and_verify()
        c._exchange.return_value={"element_on":False,"element_watts":0,"remaining_s":0}
        await c.cancel_and_verify()

    async def test_metered_stop_requires_zero(self):
        from unittest.mock import patch
        r=TowelRelay(None,*RAILS["utility"]);r.owned=True
        r._identity=AsyncMock();r._rpc=AsyncMock()
        stale=RelayState(False,310,None,True)
        good=RelayState(False,0,None,True)
        r.inspect=AsyncMock(side_effect=[stale,good])
        with patch("tested_heating_electric.electric.asyncio.sleep",new=AsyncMock()):
            self.assertEqual((await r.stop()).watts,0)
            r.inspect=AsyncMock(return_value=stale)
            with self.assertRaises(ElectricFault):await r.stop()
