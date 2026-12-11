"""Regenerate report figures from the released CSVs."""
from pathlib import Path
import csv
import math

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

ROOT = Path(__file__).resolve().parent
FIG = ROOT / "figures"
FIG.mkdir(exist_ok=True)
plt.rcParams.update({
    "font.family": "DejaVu Sans", "font.size": 9.4, "axes.spines.top": False,
    "axes.spines.right": False, "axes.labelcolor": "#25384a",
    "axes.edgecolor": "#8193a0", "text.color": "#25384a",
    "xtick.color": "#25384a", "ytick.color": "#25384a",
})
TEAL, BLUE, RED, GOLD = "#007f80", "#335c9b", "#b44743", "#aa721d"

def load(name):
    with (ROOT / "data" / (name + ".csv")).open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream))

def nums(rows, key):
    return [float(row[key]) if row[key] else math.nan for row in rows]

def time(rows):
    return [s / 60 for s in nums(rows, "elapsed_s")]

def line(ax, rows, key, label, color, *, step=False, dotted=False):
    ax.plot(time(rows), nums(rows, key), label=label, color=color, lw=1.5,
            linestyle="--" if dotted else "-", drawstyle="steps-post" if step else "default")

def finish(fig, name):
    fig.savefig(FIG / (name + ".pdf"), bbox_inches="tight", metadata={"CreationDate": None, "ModDate": None})
    plt.close(fig)

def base(bands=1, height=3):
    fig, axes = plt.subplots(bands, 1, figsize=(7, height), sharex=True, layout="constrained")
    axes = [axes] if bands == 1 else axes
    for ax in axes:
        ax.grid(axis="y", color="#dce5ec", linewidth=.7)
        ax.set_axisbelow(True)
    return fig, axes

def trace_band(ax, rows):
    for key, label, color in [("flow_c", "Measured flow", TEAL), ("requested_flow_c", "Requested flow", GOLD)]:
        if key in rows[0]:
            line(ax, rows, key, label, color, dotted=(key=="requested_flow_c"))
    if "burner" in rows[0]:
        values = nums(rows, "burner")
        ax.fill_between(time(rows), 0, 1, where=[v == 1 for v in values], step="post",
                        transform=ax.get_xaxis_transform(), label="Flame reported", color=RED, alpha=.12)
    ax.set_ylabel("Water [°C]")
    ax.legend(loc="upper right", frameon=False, ncol=3, fontsize=8)

fig, (top, bottom) = base(2, 4.15)
rows = load("automatic_proxy")
trace_band(top, rows)
line(bottom, rows, "override_c", "Temporary Bosch target", BLUE, step=True)
line(bottom, rows, "kitchen_c", "Kitchen air", TEAL)
bottom.set(ylabel="Target / air [°C]", xlabel="Minutes from first poll")
bottom.legend(loc="upper right", frameon=False, ncol=2, fontsize=8)
finish(fig, "automatic-proxy")

fig, (top, middle, bottom) = base(3, 5.35)
rows = load("dining_fan")
trace_band(top, rows)
for key, label, color in [("kitchen_c", "Kitchen", TEAL), ("dining_c", "Dining", BLUE), ("front_c", "Front Room", GOLD)]:
    line(middle, rows, key, label, color, step=True)
middle.set_ylabel("Air [°C]")
middle.legend(loc="center right", frameon=False, ncol=3, fontsize=8)
line(bottom, rows, "fan_w", "Fan", TEAL, step=True)
line(bottom, rows, "element_w", "Element", RED, step=True)
bottom.set(ylabel="Electrical [W]", xlabel="Minutes from first poll")
bottom.legend(loc="center right", frameon=False, ncol=2, fontsize=8)
finish(fig, "dining-fan")

fig, (top, middle, bottom) = base(3, 5.2)
rows = load("ensuite")
trace_band(top, rows)
line(middle, rows, "room_c", "Separate room sensor", TEAL, step=True)
line(middle, rows, "trv_air_c", "Valve-local reading", BLUE, step=True)
middle.set_ylabel("Air [°C]")
middle.legend(loc="lower right", frameon=False, fontsize=8, ncol=2)
line(bottom, rows, "meter_delta_kwh", "Published gas increment", RED, step=True)
bottom.set(ylabel="Household gas [kWh]", xlabel="Minutes from first poll")
bottom.legend(loc="upper left", frameon=False, fontsize=8)
finish(fig, "ensuite")

fig, (ax,) = base(height=2.45)
rows = load("historical_gas")
values = nums(rows, "published_kwh")
bars = ax.bar([f"{r['period']}\n{r['hours']} h" for r in rows], values, width=.56,
              color=[TEAL, BLUE, BLUE, TEAL])
ax.bar_label(bars, labels=[f"{v:.3f}" for v in values], padding=3)
ax.set(ylabel="Published gas [kWh]", ylim=(0, 29))
finish(fig, "historical-gas")

fig, axes = plt.subplots(1, 2, figsize=(7, 2.55), layout="constrained")
rows = load("towel_relays")
names = ["Front Ensuite", "Rear Ensuite", "Utility"]
for ax in axes:
    ax.grid(axis="x", color="#dce5ec")
    ax.set_axisbelow(True)
    ax.invert_yaxis()
    ax.axvline(0, color="#8193a0", lw=1)
for ax, key, label, limit in zip(axes, ("stop_after_renewal_s", "recorded_peak_w"),
                                ("Stop after renewal [s]", "Recorded peak [W]"), (19, 760)):
    values = nums(rows, key)
    ax.barh(names, [0 if math.isnan(v) else v for v in values], color=TEAL, height=.55)
    for y, v in enumerate(values):
        ax.text(v + limit * .025 if not math.isnan(v) else limit * .025, y,
                f"{v:.2f}" if key == "stop_after_renewal_s" else f"{v:.1f}" if not math.isnan(v) else "No meter",
                va="center", fontsize=8)
    ax.set(xlabel=label, xlim=(0, limit))
finish(fig, "towel-relays")
