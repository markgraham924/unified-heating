"""Local Shelly towel relay controls. Never use this adapter for the kitchen."""
from __future__ import annotations

from dataclasses import dataclass
from math import isfinite
import asyncio
import time

RAILS = {
    "front_ensuite": ("192.0.2.28", "020000000001"),
    "rear_ensuite": ("192.0.2.135", "020000000002"),
    "utility": ("192.0.2.136", "020000000003"),
}
MAX_LEASE = 60


class ElectricFault(RuntimeError):
    """The device cannot safely carry out this request."""


def decide_electric(*, need: bool, boost: bool, cheap: bool, comfort: bool = False,
                    heating_demand: bool | None, telemetry_ok: bool,
                    inhibited: bool = False) -> tuple[bool, str]:
    """Towel comfort/drying permission. Callers clear jobs on accepted CH."""
    if inhibited:
        return False, "Electric heat disabled"
    if not telemetry_ok:
        return False, "Required telemetry unavailable"
    if comfort and cheap:
        return True, "Cheap-rate room heating"
    if heating_demand is True:
        return False, "Central heating requested"
    if heating_demand is not False:
        return False, "Central heating demand unknown"
    if boost:
        return True, "Timed electric boost"
    if not need:
        return False, "No comfort or drying request"
    if not cheap:
        return False, "Waiting for a confirmed cheap slot"
    return True, "Cheap electricity and eligible demand"


def decide_kitchen_electric(*, below_target, boost, cheap, water_available,
                            commissioned, local_permit):
    """Eligibility only. A guarded plinth controller must sequence any actuation."""
    if not commissioned or local_permit is not True:
        return False, "Kitchen local safety permission unavailable"
    if below_target is not True:
        return False, "No confirmed kitchen temperature shortfall"
    if water_available is not False:
        return False, "Water heat available or pipe state unknown"
    if boost:
        return True, "Timed kitchen electric boost"
    if cheap is True:
        return True, "Cheap electricity and kitchen demand"
    return False, "Electricity not eligible"


class ElectricJobs:
    """In-memory monotonic jobs; never replay a boost after restarting HA."""
    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self.boosts = {}
        self.drying = {}

    def _remaining(self, jobs, room):
        return max(0.0, jobs.get(room, 0) - self.clock())

    def boost_remaining(self, room):
        return self._remaining(self.boosts, room)

    def dry_remaining(self, room):
        return self._remaining(self.drying, room)

    def start_boost(self, room, minutes=None, *, heating_demand=None, maximum=30):
        if room not in (*RAILS, "kitchen"):
            raise ValueError("Unknown heater")
        if room in RAILS and heating_demand is not False:
            raise ElectricFault("Central heating requested or unknown")
        duration = minutes if minutes is not None else (10 if room == "kitchen" else 30)
        if type(duration) is not int or not 1 <= duration <= min(maximum, 30):
            raise ValueError("Boost duration outside device limits")
        remaining = self.boost_remaining(room)
        if remaining:
            return remaining
        self.boosts[room] = self.clock() + 60 * duration
        return 60 * duration

    def start_drying(self, room, *, lifetime_seconds, heating_demand):
        if room not in RAILS or not isfinite(lifetime_seconds) or lifetime_seconds <= 0:
            raise ValueError("Invalid drying request")
        if heating_demand is not False:
            raise ElectricFault("Central heating requested or unknown")
        if not self.dry_remaining(room):
            self.drying[room] = self.clock() + lifetime_seconds

    def cancel(self, room):
        self.boosts.pop(room, None)
        self.drying.pop(room, None)

    def central_heating_requested(self):
        for room in RAILS:
            self.cancel(room)


@dataclass(frozen=True)
class RelayState:
    on: bool
    watts: float | None
    timer_remaining: float | None
    safe_config: bool


class TowelRelay:
    """Identity-checked relay using Shelly RPC with no automatic write retries."""
    def __init__(self, session, host, expected_mac):
        if (host, expected_mac.upper()) not in RAILS.values():
            raise ValueError("Unrecognised towel relay mapping")
        self.session = session
        self.host = host
        self.mac = expected_mac.upper()
        self.owned = False
        self._lock = asyncio.Lock()

    async def _rpc(self, method, **params):
        async with self.session.post(
            f"http://{self.host}/rpc", json={"id": 1, "method": method, "params": params},
            timeout=4, allow_redirects=False,
        ) as response:
            response.raise_for_status()
            body = await response.json(content_type=None)
        if "error" in body or "result" not in body:
            raise ElectricFault(f"{method} failed")
        return body["result"]

    async def _identity(self):
        info = await self._rpc("Shelly.GetDeviceInfo")
        if info.get("mac", "").upper() != self.mac:
            raise ElectricFault("Relay identity mismatch")

    async def inspect(self):
        await self._identity()
        config = await self._rpc("Switch.GetConfig", id=0)
        status = await self._rpc("Switch.GetStatus", id=0)
        if type(status.get("output")) is not bool:
            raise ElectricFault("Missing relay feedback")
        watts = status.get("apower")
        if watts is not None and (not isinstance(watts, (float, int)) or not isfinite(watts)):
            raise ElectricFault("Invalid power feedback")
        safe = (config.get("initial_state") == "off" and config.get("auto_off") is True
                and 0 < config.get("auto_off_delay", 0) <= MAX_LEASE
                and config.get("in_mode") == "detached" and not status.get("errors"))
        # timer_remaining is optional, varies with device firmware.
        remaining = status.get("timer_remaining")
        return RelayState(status["output"], watts, remaining, safe)

    async def set_lease(self, seconds, *, until=None):
        """One start/renew. Callers must clear jobs and latch disable on any error."""
        if type(seconds) is not int or not 1 <= seconds <= MAX_LEASE:
            raise ValueError("Relay lease must be 1 to 60 seconds")
        async with self._lock:
            state = await self.inspect()
            if not state.safe_config:
                raise ElectricFault("Relay safety settings or device fault")
            if self.owned != state.on:
                raise ElectricFault("Local stop or external start; do not restart")
            if until is not None:
                seconds=min(seconds,int(until-time.time()))
                if seconds<1:
                    return None
            await self._rpc("Switch.Set", id=0, on=True, toggle_after=seconds)
            self.owned = True
            state = await self.inspect()
            if not state.on:
                raise ElectricFault("Relay did not confirm start")
            return state

    async def stop(self):
        async with self._lock:
            await self._identity()
            await self._rpc("Switch.Set", id=0, on=False)
            state = await self.inspect()
            if state.on:
                raise ElectricFault("Relay did not confirm stop")
            self.owned = False
            if state.watts is not None and abs(state.watts) > 3:
                # Relay feedback and a meter can briefly disagree during settling.
                for _ in range(4):
                    await asyncio.sleep(.5)
                    state = await self.inspect()
                    if not state.on and state.watts is not None and abs(state.watts) <= 3:
                        return state
                raise ElectricFault("Relay reports off but load remains; isolate and inspect")
            return state
