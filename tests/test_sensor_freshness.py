"""Run the real state reader with a clock and an HA state stub."""
import ast
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace


def test_fresh_packet_arriving_during_bosch_read_is_accepted():
    path = Path(__file__).resolve().parents[1] / "custom_components/unified_heating/controller.py"
    tree = ast.parse(path.read_text())
    controller = next(node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == "Controller")
    reader = next(node for node in controller.body if isinstance(node, ast.FunctionDef) and node.name == "state")
    module = ast.Module(body=[reader], type_ignores=[])
    globals_ = {"time": lambda: 1003}
    exec(compile(module, str(path), "exec"), globals_)
    packet = SimpleNamespace(state="15.9", last_reported=datetime.fromtimestamp(1002, timezone.utc))
    controller = SimpleNamespace(ts=1000, hass=SimpleNamespace(states={"kitchen": packet}))
    assert globals_["state"](controller, "kitchen", 900) is packet
    packet.last_reported = datetime.fromtimestamp(50, timezone.utc)
    assert globals_["state"](controller, "kitchen", 900) is None
