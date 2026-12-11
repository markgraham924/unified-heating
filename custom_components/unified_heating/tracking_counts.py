"""Pure observed heating metrics. Timestamp inputs are UTC epoch seconds."""
from math import isfinite

ROOMS=("front_room","dining_room","front_bedroom","kitchen","front_ensuite","rear_ensuite","utility")
def number(x):
    try:
        v=float(x)
        return v if isfinite(v) else None
    except (TypeError,ValueError):return None

class Counts:
    def __init__(self):
        self.date=None
        self.daily={}
        self.last_run=None
        self.last_sample=None
        self.prev=None
        self.ignition=None
        self.run_start=None
        self.room_seen=set()
        self.meter_seen=set()

    def sample(self,now,at_midnight,day,frame):
        ts=now
        old_day=self.date
        if old_day!=day:
            self.date=day
            self.daily={"starts":0,"ch_minutes":0,"ch_observed":0}
            self.room_seen.clear()
            self.meter_seen.clear()
        prev=self.prev
        if prev is not None and 0<=ts-self.last_sample<=120:
            start=max(self.last_sample,at_midnight)
            minutes=max(0,ts-start)/60
            if prev["active"] is not None:self.daily["ch_observed"]=self.daily.get("ch_observed",0)+minutes
            if prev["active"] is True:self.daily["ch_minutes"]=self.daily.get("ch_minutes",0)+minutes
            if prev["flame"] is False and frame["flame"] is True:self.ignition=ts
            if frame["flame"] is not True:self.ignition=None
            if frame["active"] is True and self.ignition is not None and ts-self.ignition<=30:
                self.daily["starts"]=self.daily.get("starts",0)+1
                self.ignition=None
            if prev["active"] is False and frame["active"] is True:self.run_start=ts
            if frame["active"] is False and self.run_start is not None:
                self.last_run=round((ts-self.run_start)/60,2)
                self.run_start=None
            if frame["active"] is None:self.run_start=None
            for k in ROOMS:
                if (d:=prev["deficits"].get(k)) is not None:
                    self.room_seen.add(k)
                    if d>0:self.daily[k]=self.daily.get(k,0)+minutes
            for k,n in frame["meters"].items():
                p=prev["meters"].get(k)
                if old_day==day and n is not None and p is not None and n>=p:
                    self.meter_seen.add(k)
                    self.daily["kwh_"+k]=self.daily.get("kwh_"+k,0)+n-p
        else:
            self.run_start=None
            self.ignition=None
        self.last_sample=ts
        self.prev=frame
