"""Which Incus setup installs, from what `apt-cache madison` prints (2026-12-23)."""

import pytest
from test_flow import FakeHost, console, ctx_for

from corral_setup import incus_version, steps
from corral_setup.host import Result
from corral_setup.ui import Abort

ZABBLY = "https://pkgs.zabbly.com/incus/stable resolute/main amd64 Packages"
UBUNTU = ("     incus |    6.0.5-8 | http://archive.ubuntu.com/ubuntu resolute/universe amd64 "
          "Packages\n")


def madison(*versions):
    return "".join(f"     incus | 1:{v} | {ZABBLY}\n" for v in versions) + UBUNTU


@pytest.mark.parametrize("versions, expected", [
    (["7.8-ubuntu26.04-202612181627", "7.7-ubuntu26.04-202612061646"], "7.8"),
    (["7.9-ubuntu26.04-1", "7.8-ubuntu26.04-1"], "7.8"),        # tested wins over newer
    (["7.10-ubuntu26.04-1", "7.9-ubuntu26.04-1"], "7.10"),      # numbers, not text
    (["7.5.1-ubuntu26.04-1"], "7.5.1"),
    (["8.0-ubuntu26.04-1", "7.4-ubuntu26.04-1"], None),         # another series, too old
    ([], None),
])
def test_the_newest_tested_build_is_chosen(versions, expected):
    build = incus_version.choose(incus_version.offered(madison(*versions)))
    assert (build and build.name) == expected


def test_the_newest_build_of_one_version_is_chosen():
    offered = incus_version.offered(madison("7.8-ubuntu26.04-2", "7.8-ubuntu26.04-1"))
    assert incus_version.choose(offered).package == "1:7.8-ubuntu26.04-2"


def choose(tmp_path, versions, answers=None):
    host = FakeHost({("apt-cache", "madison"): Result(0, madison(*versions), "")})
    return steps.Incus()._choose_build(ctx_for(host, console(answers, tmp_path)))


def test_an_untested_version_is_asked_about_first(tmp_path):
    with pytest.raises(Abort, match="incus_untested"):          # no answer is not a yes
        choose(tmp_path, ["7.9-ubuntu26.04-1"])
    with pytest.raises(Abort, match="7.9 was not accepted"):
        choose(tmp_path, ["7.9-ubuntu26.04-1"], {"incus_untested": False})
    assert choose(tmp_path, ["7.9-ubuntu26.04-1"], {"incus_untested": True}).name == "7.9"


def test_no_supported_version_says_what_there_is(tmp_path):
    with pytest.raises(RuntimeError, match="it has 8.0"):
        choose(tmp_path, ["8.0-ubuntu26.04-1"])
