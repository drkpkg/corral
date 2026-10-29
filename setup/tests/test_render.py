import json

import pytest

from corral_setup import render


def test_domain_checks():
    assert render.check_domain("home.arpa") == []
    assert render.check_domain("home.example.local")[0].startswith("warning:")
    assert render.check_domain("Home_Bad")[0].endswith("dots)")


@pytest.mark.parametrize("name,ok", [("ana", True), ("root", False), ("Ana", False), ("", False)])
def test_user_checks(name, ok):
    assert (render.check_user(name) == []) is ok


def test_krb5_conf_never_canonicalises_through_dns():
    conf = render.krb5_conf("HOME.EXAMPLE.LOCAL", "home.example.local")
    assert "default_realm = HOME.EXAMPLE.LOCAL" in conf
    assert "dns_canonicalize_hostname = false" in conf and "rdns = false" in conf
    assert render.parse_ini_value(conf, "default_realm") == "HOME.EXAMPLE.LOCAL"


def test_env_round_trip_and_order():
    values = {"CORRAL_LISTEN": "10.0.0.5:7443", "CORRAL_ENV": "production",
              "CORRAL_SECRET_KEY": "s"}
    text = render.corral_env(values)
    assert text.index("CORRAL_ENV") < text.index("CORRAL_SECRET_KEY") < text.index("CORRAL_LISTEN")
    assert render.parse_env(text) == values


def test_preseed_sets_a_real_cluster_address():
    doc = json.loads(render.preseed(member="node01", address="192.0.2.10",
                                    pool={"name": "corral", "kind": "loop", "size": "100GiB"},
                                    bridge_cidr="10.97.0.1/24"))
    assert doc["config"]["cluster.https_address"] == "192.0.2.10:8443"
    assert doc["storage_pools"][0]["config"] == {"size": "100GiB"}
    assert doc["profiles"][0]["devices"]["root"]["pool"] == "corral"


def test_dnsmasq_records_for_the_lan_dns():
    lines = render.dnsmasq_records("home.example.local", "HOME.EXAMPLE.LOCAL", "192.0.2.10")
    assert "host-record=corral.home.example.local,192.0.2.10" in lines
    assert "srv-host=_kerberos._udp.home.example.local,kdc.home.example.local,88" in lines


def test_ports_from_ss_and_proxy_devices():
    ss = "LISTEN 0 4096 0.0.0.0:22 0.0.0.0:*\nLISTEN 0 511 [::]:8443 [::]:*\n"
    assert render.listening_ports(ss) == {22, 8443}
    instances = [{"name": "edge", "devices": {"http": {"type": "proxy",
                                                       "listen": "tcp:0.0.0.0:80"}}},
                 {"name": "dns", "expanded_devices": {"d": {"type": "proxy",
                                                            "listen": "udp:192.0.2.10:53"}}}]
    assert render.proxy_ports(instances) == {80: "edge", 53: "dns"}


@pytest.mark.parametrize("stderr,verdict", [
    ("kinit: Client 'x@R' not found in Kerberos database while getting initial credentials",
     "answered"),
    ("kinit: Cannot contact any KDC for realm 'ATHENA.MIT.EDU' while getting initial "
     "credentials", "unreachable"),
    ("something else", "unknown"),
])
def test_kerberos_probe(stderr, verdict):
    assert render.kerberos_probe(stderr) == verdict


LSBLK = json.dumps({"blockdevices": [
    {"name": "sda", "path": "/dev/sda", "type": "disk", "fstype": None, "mountpoints": [None],
     "children": [{"name": "sda1", "type": "part", "fstype": "ext4"}]},
    {"name": "sdb", "path": "/dev/sdb", "type": "disk", "fstype": None, "mountpoints": [None]},
    {"name": "sdc", "path": "/dev/sdc", "type": "disk", "fstype": "btrfs", "mountpoints": [None]},
]})


def test_only_an_empty_whole_disk_is_accepted():
    assert render.empty_disk(LSBLK, "/dev/sdb") == []
    assert "has partitions" in render.empty_disk(LSBLK, "/dev/sda")[0]
    assert "btrfs filesystem" in render.empty_disk(LSBLK, "/dev/sdc")[0]
    assert "not a disk" in render.empty_disk(LSBLK, "/dev/sdz")[0]


def test_a_bridge_subnet_that_overlaps_a_host_route_is_found():
    routes = ("default via 192.0.2.1 dev wlp6s0\n"
              "10.42.0.0/24 dev enp5s0 proto kernel scope link src 10.42.0.59\n"
              "172.17.0.0/16 dev docker0\n")
    assert render.overlapping_routes("10.42.0.1/24", routes) == [
        "10.42.0.0/24 dev enp5s0 proto kernel scope link src 10.42.0.59"]
    assert render.overlapping_routes("10.97.0.1/24", routes) == []
