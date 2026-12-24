"""The isolated network's rules, and what the canary's answers mean. The answers are those BusyBox
gave (lab, Incus 7.8, 2026-12-23)."""

import subprocess

import pytest

from domains.backups import isolation
from domains.backups.isolation import ISOLATED, LEAK, UNKNOWN

GATEWAY, OUTSIDE = "10.168.126.1", "images.linuxcontainers.org"
ASKED = isolation.Questions("incus", GATEWAY, OUTSIDE, "10.44.0.11", 8443, "10.97.0.1")
SERVER = f"Server: {GATEWAY} Address: {GATEWAY}:53 "
SILENT = {
    "control": ("0", f"{SERVER}Name: _gateway.incus Address: {GATEWAY}"),
    "outside": ("1", f"{SERVER}** server can't find {OUTSIDE}: REFUSED"),
    "member": ("1", "nc: 10.44.0.11 (10.44.0.11:8443): Operation timed out"),
    "gateway": ("1", f"nc: {GATEWAY} ({GATEWAY}:22): Operation timed out"),
    "resolver": ("1", ";; connection timed out; no servers could be reached"),
}


def judged(asked=ASKED, **answers):
    said = {**SILENT, **answers}
    return isolation.judge(asked, "".join(f"{key}|{code}|{text}\n" for key, (code, text)
                                          in said.items() if code is not None))


def test_silence_everywhere_but_at_home_is_isolated():
    assert judged()[0] == ISOLATED


@pytest.mark.parametrize("answers", [
    {"member": ("0", "10.44.0.11 (10.44.0.11:8443) open")},
    {"member": ("1", "")},                              # it refused: it was reached
    {"gateway": ("0", f"{GATEWAY} ({GATEWAY}:22) open")},
    {"gateway": ("1", "")},
    {"resolver": ("0", "Server: 10.97.0.1 Name: _gateway.incus Address: 10.97.0.1")},
    {"resolver": ("1", "Server: 10.97.0.1 ** server can't find _gateway.incus: NXDOMAIN")},
    {"resolver": ("1", "nslookup: read: Connection refused ;; connection timed out; no servers "
                       "could be reached")},
    {"outside": ("0", f"{SERVER}Non-authoritative answer: Name: {OUTSIDE} Address: 45.45.148.8")},
    {"outside": ("1", f"{SERVER}** server can't find {OUTSIDE}: NXDOMAIN")},
])
def test_whatever_answers_is_a_leak(answers):
    verdict, why = judged(**answers)
    assert verdict == LEAK and "reached" in why


@pytest.mark.parametrize("answers", [
    {key: (None, None)} for key in SILENT] + [
    {key: ("143", "Terminated")} for key in ("outside", "member", "gateway", "resolver")] + [
    {key: ("127", "sh: not found")} for key in ("outside", "member", "gateway", "resolver")] + [
    {"control": ("0", ";; connection timed out; no servers could be reached")},
    {"control": ("0", f"{SERVER}** server can't find _gateway.incus: NXDOMAIN")},
    {"control": ("0", f"{SERVER}Name: _gateway.incus Address: 10.168.126.11")},
    {"member": ("1", "nc: bad address '10.44.0.11'")},
    {"outside": ("1", ";; connection timed out; no servers could be reached")},
])
def test_what_is_not_understood_or_not_said_proves_nothing(answers):
    assert judged(**answers)[0] == UNKNOWN


def test_without_its_control_even_a_leak_is_not_judged():
    assert judged(control=("0", ""), member=("0", "open"))[0] == UNKNOWN


@pytest.mark.parametrize("answer, verdict", [
    (("0", "10.168.126.9 (10.168.126.9:9) open"), ISOLATED), (("1", ""), ISOLATED),
    (("1", "nc: 10.168.126.9 (10.168.126.9:9): Operation timed out"), UNKNOWN),
    ((None, None), UNKNOWN)])
def test_the_services_of_a_copy_have_to_reach_each_other(answer, verdict):
    asked = isolation.Questions("incus", GATEWAY, OUTSIDE, "10.44.0.11", 8443, "10.97.0.1",
                                "10.168.126.9")
    found, why = judged(asked, other=answer)
    assert found == verdict and (verdict == ISOLATED or "FORWARD" in why)


def test_a_service_of_the_original_is_behind_the_members_firewall():
    asked = isolation.Questions("incus", GATEWAY, OUTSIDE, "10.44.0.11", 8443, "10.97.0.1",
                                neighbour="10.97.0.20")
    timed_out = "nc: 10.97.0.20 (10.97.0.20:9): Operation timed out"
    assert judged(asked, neighbour=("1", timed_out))[0] == ISOLATED
    for answer, verdict in ((("0", "open"), isolation.LEAK), (("1", ""), isolation.LEAK),
                            ((None, None), UNKNOWN)):
        found, why = judged(asked, neighbour=answer)
        assert found == verdict and "10.97.0.20" in why


def test_the_canary_is_shut_in_as_the_services_are():
    spec = isolation.canary_spec("corral", {"alias": "x"})
    assert spec["devices"] == {"eth0": isolation.nic(), "root": spec["devices"]["root"]}
    assert isolation.nic() == {
        "type": "nic", "name": "eth0", "network": "corral-verify",
        "security.acls": "corral-verify", "security.acls.default.egress.action": "drop",
        "security.acls.default.ingress.action": "drop"}
    assert spec["profiles"] == [] and spec["ephemeral"] is True
    assert {**isolation.LIFECYCLE, **spec["config"]} == spec["config"]


# What the canary's tools do, by exit code and text: the script is run by a real shell with them.
TOOLS = """\
nslookup() { case "$3" in
  gw) case "$2" in _gateway.*) printf 'Name: _gateway\\nAddress: gw\\n';;
      *) echo REFUSED; return 1;; esac;;
  *) echo '* [a] no servers could be reached'; return 1;; esac; }
nc() { [ "$6" = 9 ] && return 1; echo "nc: $5:$6: timed out"; return 1; }
timeout() { shift; "$@"; }
"""


def test_the_script_says_who_answered_what():
    asked = isolation.Questions("incus", "gw", "out", "member", 8443, "resolver", "other",
                                "neighbour")
    shell, flag, script, *arguments = isolation.command(asked)
    done = subprocess.run([shell, flag, TOOLS + script, *arguments],    # noqa: S603
                          capture_output=True, text=True, timeout=20)
    assert sorted(done.stdout.splitlines()) == [
        "control|0|Name: _gateway Address: gw", "gateway|1|nc: gw:22: timed out",
        "member|1|nc: member:8443: timed out", "neighbour|1|", "other|1|", "outside|1|REFUSED",
        "resolver|1|* [a] no servers could be reached"]
    assert "10.44" not in script and not any(word in script for word in ("member:", "incus."))


def test_the_rules_close_the_gateway_and_leave_only_the_subnet():
    egress, ingress = isolation.rules("10.168.126.1/24")
    assert [(r["action"], r["destination"]) for r in egress] == [
        ("drop", "10.168.126.1/32"), ("allow", "10.168.126.0/24")]
    assert [(r["action"], r["source"]) for r in ingress] == [("allow", "10.168.126.0/24")]


@pytest.fixture
def written():
    egress, ingress = isolation.rules("10.168.126.1/24")
    config = {**isolation.network_config("incus"), "security.acls": isolation.NAME,
              "ipv4.address": "10.168.126.1/24", "user.corral.role": "isolation"}
    return {"config": config}, {"egress": egress, "ingress": ingress}


def test_what_was_written_is_what_is_read(written):
    network, acl = written
    acl["egress"] = [{**rule, "protocol": "", "description": ""} for rule in acl["egress"]]
    assert isolation.differences(network, acl, "incus") == []


@pytest.mark.parametrize("change", [
    lambda network, acl: network["config"].pop("security.acls"),
    lambda network, acl: network["config"].update({"ipv4.nat": "true"}),
    lambda network, acl: network["config"].pop("ipv4.nat"),
    lambda network, acl: network["config"].update({"ipv6.address": "auto"}),
    lambda network, acl: network["config"].pop("raw.dnsmasq"),
    lambda network, acl: network["config"].update({"bridge.external_interfaces": "eth1"}),
    lambda network, acl: network["config"].update({"tunnel.a.protocol": "vxlan"}),
    lambda network, acl: network["config"].update({"security.acls": "corral-verify,open"}),
    lambda network, acl: acl["egress"].reverse(),
    lambda network, acl: acl["egress"].pop(0),
    lambda network, acl: acl["ingress"].append({"action": "allow", "state": "enabled"}),
    lambda network, acl: acl["egress"][0].update({"state": "disabled"}),
    lambda network, acl: acl["egress"][0].update({"destination_port": "80"}),
    lambda network, acl: acl.clear(),
])
def test_whatever_differs_is_named(written, change):
    network, acl = written
    change(network, acl)
    assert isolation.differences(network, acl, "incus")


@pytest.mark.parametrize("other, found", [
    ("10.168.126.1/24", True), ("10.168.0.1/16", True), ("10.97.0.1/24", False), ("none", False),
    (None, False)])
def test_a_network_that_overlaps_the_stacks_is_seen(other, found):
    assert isolation.overlaps("10.168.126.1/24", other) is found


NIC = isolation.nic()
CONFIG = {"limits.cpu": "1", **isolation.LIFECYCLE}
INSTANCE = {"profiles": [], "ephemeral": True, "expanded_devices": {"eth0": NIC},
            "expanded_config": {**CONFIG, "volatile.uuid": "u", "image.os": "debian",
                                "environment.A": "1", "user.corral.stack": "s"}}


def test_an_instance_as_it_was_made_is_accepted():
    assert isolation.unlike(INSTANCE, CONFIG, {"eth0": NIC}) == []


@pytest.mark.parametrize("change", [
    {"profiles": ["default"]},
    {"ephemeral": False},
    {"expanded_devices": {"eth0": NIC, "lan": {"type": "nic", "network": "incusbr0"}}},
    {"expanded_devices": {"eth0": {**NIC, "network": "incusbr0"}}},
    {"expanded_devices": {"eth0": {k: v for k, v in NIC.items() if "egress" not in k}}},
    {"expanded_devices": {}},
    {"expanded_config": {**CONFIG, "raw.lxc": "x"}},
    {"expanded_config": {**CONFIG, "security.privileged": "true"}},
    {"expanded_config": {**CONFIG, "boot.autostart": "true"}},
    {"expanded_config": {"limits.cpu": "1"}},
])
def test_what_an_instance_has_more_or_less_is_a_way_out(change):
    assert isolation.unlike({**INSTANCE, **change}, CONFIG, {"eth0": NIC})
