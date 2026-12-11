"""Verify known transitions, offline gaps and independent metered energy."""
import sys
import unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"custom_components/unified_heating"))
from tracking_counts import Counts

def frame(f=False,c=False,deficit=0.3,kwh=4):
    return {"flame":f,"active":c,"deficits":{"kitchen":deficit},"meters":{"utility":kwh}}

class MetricsTest(unittest.TestCase):
    def test_single_verified_ch_start_and_elapsed(self):
        b=Counts()
        for ts,fr in [(0,frame()),(1,frame(True,False)),(4,frame(True,True)),(64,frame(True,True,kwh=4.2)),(94,frame())]:
            b.sample(ts,0,"one",fr)
        self.assertEqual(b.daily["starts"],1)
        self.assertEqual(b.last_run,1.5)
        self.assertAlmostEqual(b.daily["ch_minutes"],1.5)
        self.assertAlmostEqual(b.daily["kwh_utility"],.2)
        self.assertAlmostEqual(b.daily["kitchen"],94/60)
    def test_no_starts_or_runtime_in_dhw_and_offline(self):
        b=Counts()
        for ts,fr in [(0,frame()),(1,frame(True,False)),(130,frame(True,True)),(140,frame())]:
            b.sample(ts,0,"one",fr)
        self.assertEqual(b.daily["starts"],0)
        self.assertIsNone(b.last_run)
        self.assertLess(b.daily["kitchen"],1)
    def test_midnight_only_counts_new_day_minutes(self):
        b=Counts()
        b.sample(55,0,"one",frame())
        b.sample(70,60,"two",frame())
        self.assertAlmostEqual(b.daily["kitchen"],10/60)
        self.assertNotIn("kwh_utility",b.daily)
    def test_stale_or_missing_non_numeric_inputs(self):
        b=Counts()
        for ts in (0,20):
            b.sample(ts,0,"one",frame(None,None,None,None))
        self.assertNotIn("kitchen",b.room_seen)
        self.assertNotIn("utility",b.meter_seen)
        self.assertEqual(b.daily["ch_observed"],0)
if __name__=="__main__":unittest.main()
