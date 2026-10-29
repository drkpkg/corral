"""Incus's metrics, as measured on the lab (metrics_lab.txt, 2026-10-13)."""

import pathlib

from domains.monitor import prometheus

LAB = (pathlib.Path(__file__).parent / "metrics_lab.txt").read_text()


def test_the_lab_metrics_read_per_instance_and_pool():
    found = prometheus.counters(LAB)
    probe = found["instances"]["default/mon-probe"]
    assert probe["cpu_seconds"] == 0.668756 + 0.517733            # user + system
    assert probe["cpus"] == 1
    assert probe["memory_total"] == 268435456                      # its 256MiB limit
    assert probe["memory_used"] == 268435456 - 243970048           # MemTotal - MemAvailable
    assert probe["rx"] == 1922                                     # eth0, not lo
    assert probe["processes"] == 14
    assert found["instances"]["default/mon-oci"]["memory_total"] == 8.053196e9   # no limit
    assert found["pools"]["corral"] == {"used": 1.203335168e9, "size": 1.7179869184e10}


def test_lines_it_does_not_understand_are_skipped():
    text = 'garbage\nincus_procs_total{name="x",project="p"} not-a-number\n' \
           'incus_procs_total{name="x",project="p"} 3\n'
    assert prometheus.counters(text)["instances"]["p/x"]["processes"] == 3
