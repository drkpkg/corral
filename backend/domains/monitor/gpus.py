"""
GPU sensors (ADR 0018, "As built: GPU sensors"). Incus reports no GPU figure: /1.0/metrics has
none, and /1.0/resources describes each card but not its use. The member's sysfs has them, and a
container sees the host's /sys/bus/pci (measured on gb, 2026-10-29), so they are read through
Incus's file API from the member's ingress instance, which corral owns and runs on every member
with an ingress. No host agent (ADR 0002).

What each driver publishes, under /sys/bus/pci/devices/<pci>:

- hwmon/hwmon*/ (i915, xe, amdgpu): `temp1_input` (m°C), `fan1_input` (RPM), `power1_max` (µW),
  and either `power1_average`/`power1_input` (µW) or `energy1_input` (µJ, a counter whose rate
  is the power);
- i915: drm/<card>/`gt_act_freq_mhz` and `gt_max_freq_mhz`; xe: tile0/gt0/freq0/`act_freq` and
  `max_freq`;
- amdgpu: `gpu_busy_percent`, `mem_info_vram_used` and `mem_info_vram_total` (bytes).

NVIDIA's driver publishes none of these, and Intel's use and memory need perf or debugfs, which a
container cannot read: they stay unknown.
"""

SYS = "/sys/bus/pci/devices"
# Read every tick. Maxima and the VRAM size are read once, when the files are found.
LIVE = {
    "temperature": ("temp1_input",),
    "fan": ("fan1_input",),
    "power": ("power1_average", "power1_input"),
    "energy": ("energy1_input",),
}
FIXED = {"power_max": ("power1_max",)}
AMD = {"busy": "gpu_busy_percent", "vram_used": "mem_info_vram_used"}
AMD_FIXED = {"vram_total": "mem_info_vram_total"}
SCALE = {"temperature": 1e-3, "power": 1e-6, "power_max": 1e-6, "energy": 1e-6}
FIGURES = ("temperature", "power", "power_max", "fan", "frequency", "frequency_max", "busy",
           "vram_used", "vram_total")


def cards(resources: dict) -> list[dict]:
    return [{"pci": card.get("pci_address"), "product": card.get("product"),
             "vendor": card.get("vendor"), "driver": card.get("driver"),
             "card": (card.get("drm") or {}).get("card_name")}
            for card in (resources.get("gpu") or {}).get("cards") or []
            if card.get("pci_address")]


def _entries(read, path: str) -> set[str]:
    # /sys/bus/pci/devices/<pci> is a symlink, and the file API answers a symlink with its
    # target; with a trailing slash it lists the directory (measured on gb, 2026-10-29).
    found = read(path.rstrip("/") + "/")
    return set(found) if isinstance(found, list) else set()


def _number(read, path: str) -> float | None:
    raw = read(path)
    if not isinstance(raw, bytes):
        return None
    try:
        return float(raw.decode().strip())
    except ValueError:
        return None


def discover(read, card: dict) -> dict:
    """Which sensor files the card has: {"live": {figure: path}, "fixed": {figure: value}}.
    `read(path)` is the file API's: bytes, a directory's entry names, or None."""
    base = f"{SYS}/{card['pci']}"
    entries = _entries(read, base)
    live, fixed = {}, {}
    for hwmon in sorted(_entries(read, f"{base}/hwmon")) if "hwmon" in entries else []:
        files = _entries(read, f"{base}/hwmon/{hwmon}")
        for figures, into in ((LIVE, live), (FIXED, fixed)):
            for figure, names in figures.items():
                name = next((n for n in names if n in files), None)
                if name and figure not in into:
                    into[figure] = f"{base}/hwmon/{hwmon}/{name}"
    if "power" in live:
        live.pop("energy", None)
    for figure, name in AMD.items():
        if name in entries:
            live[figure] = f"{base}/{name}"
    for figure, name in AMD_FIXED.items():
        if name in entries:
            fixed[figure] = f"{base}/{name}"
    frequency = None
    if card.get("card") and "drm" in entries:
        drm = f"{base}/drm/{card['card']}"
        if "gt_act_freq_mhz" in _entries(read, drm):
            frequency = (f"{drm}/gt_act_freq_mhz", f"{drm}/gt_max_freq_mhz")
    if frequency is None and "tile0" in entries:
        xe = f"{base}/tile0/gt0/freq0"
        if "act_freq" in _entries(read, xe):
            frequency = (f"{xe}/act_freq", f"{xe}/max_freq")
    if frequency:
        live["frequency"], fixed["frequency_max"] = frequency
    values = {}
    for figure, path in fixed.items():
        value = _number(read, path)
        values[figure] = value * SCALE.get(figure, 1) if value is not None else None
    return {"live": live, "fixed": values}


def reading(read, found: dict) -> dict:
    """The live figures now, in their units (°C, W, RPM, MHz, %, bytes); the energy counter in
    joules, for the sampler to turn into a rate."""
    values = {}
    for figure, path in found["live"].items():
        value = _number(read, path)
        values[figure] = value * SCALE.get(figure, 1) if value is not None else None
    return values


def blank(card: dict, reason: str) -> dict:
    return {"pci": card["pci"], "product": card["product"], "vendor": card["vendor"],
            "driver": card["driver"], "status": "unknown", "reason": reason,
            **dict.fromkeys(FIGURES)}
