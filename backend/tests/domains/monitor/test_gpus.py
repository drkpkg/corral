"""
GPU sensors from sysfs (ADR 0018, "As built: GPU sensors"): which files each driver has, and
their units. The i915 layout is the Arc A770's on gb (2026-10-29).
"""

import pytest

from domains.monitor import gpus

A770 = "/sys/bus/pci/devices/0000:2b:00.0"
I915 = {
    f"{A770}/hwmon/hwmon3/temp1_input": b"58000\n",
    f"{A770}/hwmon/hwmon3/fan1_input": b"1150\n",
    f"{A770}/hwmon/hwmon3/energy1_input": b"84871638793\n",
    f"{A770}/hwmon/hwmon3/power1_max": b"190000000\n",
    f"{A770}/drm/card0/gt_act_freq_mhz": b"0\n",
    f"{A770}/drm/card0/gt_max_freq_mhz": b"2400\n",
    f"{A770}/vendor": b"0x8086\n",
}
RX = "/sys/bus/pci/devices/0000:03:00.0"
AMDGPU = {
    f"{RX}/hwmon/hwmon1/temp1_input": b"45000",
    f"{RX}/hwmon/hwmon1/power1_average": b"31000000",
    f"{RX}/hwmon/hwmon1/power1_max": b"203000000",
    f"{RX}/gpu_busy_percent": b"37",
    f"{RX}/mem_info_vram_used": b"1073741824",
    f"{RX}/mem_info_vram_total": b"8589934592",
}


def reader(files: dict):
    def read(path):
        if path in files:
            return files[path]
        if path.startswith("/sys/bus/pci/devices/") and path.count("/") == 5:
            return b"/sys/devices/pci0000:00/" + path.encode()     # a symlink: its target
        prefix = path.rstrip("/") + "/"
        entries = sorted({p[len(prefix):].split("/")[0] for p in files if p.startswith(prefix)})
        return entries or None
    return read


def card(pci, driver, name="card0"):
    return {"pci": pci, "product": "x", "vendor": "y", "driver": driver, "card": name}


def test_i915_has_temperature_fan_energy_and_frequency_but_no_use_or_vram():
    found = gpus.discover(reader(I915), card("0000:2b:00.0", "i915"))
    assert set(found["live"]) == {"temperature", "fan", "energy", "frequency"}
    assert found["fixed"] == {"power_max": 190.0, "frequency_max": 2400.0}
    values = gpus.reading(reader(I915), found)
    assert values == {"temperature": 58.0, "fan": 1150.0,
                      "energy": pytest.approx(84871.638793), "frequency": 0.0}


def test_amdgpu_has_use_and_vram_and_an_instant_power():
    found = gpus.discover(reader(AMDGPU), card("0000:03:00.0", "amdgpu", name=None))
    values = gpus.reading(reader(AMDGPU), found)
    assert values == {"temperature": 45.0, "power": 31.0, "busy": 37.0,
                      "vram_used": 1073741824.0}
    assert found["fixed"] == {"power_max": 203.0, "vram_total": 8589934592.0}


def test_a_card_without_sensors_has_nothing_to_read():
    found = gpus.discover(reader({"/sys/bus/pci/devices/0000:01:00.0/vendor": b"0x10de"}),
                          card("0000:01:00.0", "nvidia"))
    assert found == {"live": {}, "fixed": {}}


def test_a_value_that_is_not_a_number_is_unknown():
    files = {**I915, f"{A770}/hwmon/hwmon3/temp1_input": b"N/A\n"}
    found = gpus.discover(reader(files), card("0000:2b:00.0", "i915"))
    assert gpus.reading(reader(files), found)["temperature"] is None


def test_a_blank_card_says_why_and_has_no_figure():
    blank = gpus.blank(card("0000:2b:00.0", "i915"), "no ingress")
    assert blank["status"] == "unknown" and blank["reason"] == "no ingress"
    assert all(blank[figure] is None for figure in gpus.FIGURES)
