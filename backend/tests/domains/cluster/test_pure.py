import pytest

from domains.cluster.capacity import pool_capacity, pool_kind
from domains.cluster.quorum import quorum
from domains.cluster.sizes import format_size, parse_size
from tests.infrastructure.incus.fake import fixture

GiB = 2**30


@pytest.mark.parametrize("text,size", [
    ("200MiB", 200 * 2**20), ("5GiB", 5 * GiB), ("10GB", 10**10), ("1073741824", GiB),
    ("1.5GiB", 3 * GiB // 2),
])
def test_parse_size(text, size):
    assert parse_size(text) == size


def test_format_size_round_trips():
    assert format_size(6 * GiB) == "6GiB"
    assert parse_size(format_size(123456789)) == 123456789


def test_a_cluster_of_one_has_quorum_and_no_tolerance():
    members = fixture("cluster_members")["body"]["metadata"]
    result = quorum(members)
    assert result == {"status": "ok", "voters": 1, "online_voters": 1, "offline_voters": [],
                      "tolerance": 0, "note": result["note"]}
    assert "stops the cluster's API" in result["note"]


def test_three_voters_tolerate_one_and_an_offline_voter_degrades():
    def member(name, status="Online"):
        return {"server_name": name, "roles": ["database"], "status": status}
    assert quorum([member("a"), member("b"), member("c")])["tolerance"] == 1
    degraded = quorum([member("a"), member("b"), member("c", "Offline")])
    assert degraded["status"] == "degraded"
    assert degraded["offline_voters"] == ["c"]
    assert degraded["tolerance"] == 0


@pytest.mark.parametrize("pool,kind", [("default", "disk"), ("dirpool", "dir"),
                                       ("looppool", "loop")])
def test_pool_kinds_from_recorded_config(pool, kind):
    meta = fixture(f"pool_{pool}")["body"]["metadata"]
    assert pool_kind(meta["driver"], meta["config"]) == kind


def _volumes(pool, states):
    volumes = []
    for volume in fixture(f"pool_{pool}_volumes")["body"]["metadata"]:
        entry = dict(volume)
        if volume["type"] != "image":
            entry["state"] = fixture(states[volume["name"]])["body"]["metadata"]
        volumes.append(entry)
    return volumes


def _capacity(pool, states, managed=frozenset()):
    meta = fixture(f"pool_{pool}")["body"]["metadata"]
    return pool_capacity(pool=pool, member="corral-lab-2", driver=meta["driver"],
                         config=meta["config"],
                         resources=fixture(f"pool_{pool}_resources")["body"]["metadata"]["space"],
                         volumes=_volumes(pool, states), managed=set(managed))


def test_a_dir_pool_books_quotas_it_does_not_enforce():
    result = _capacity("dirpool", {"gb-like": "state_dirpool_gb-like"})
    assert result["booked"] == 3 * GiB
    assert result["booked_unmanaged"] == 3 * GiB
    assert result["quota_enforced"] is False
    assert result["free"] == result["total"] - max(3 * GiB, result["used"])


def test_a_volume_without_quota_or_measured_use_makes_the_pool_unknown():
    result = _capacity("looppool", {"nosize": "state_looppool_nosize"})
    assert result["booked"] is None and result["free"] is None
    [unknown] = result["unknown_volumes"]
    assert (unknown["project"], unknown["type"], unknown["name"]) == ("default", "custom", "nosize")
    assert result["growable"] is True and result["size"] == 5 * GiB


def test_image_volumes_book_nothing_and_show_in_real_use():
    result = _capacity("default", {"b-data": "state_default_b-data"})
    assert result["booked"] == 200 * 2**20          # b-data's quota, in project team-b
    assert result["free"] == result["total"] - result["used"]   # used > booked: images count


def test_managed_and_unmanaged_are_split():
    result = _capacity("default", {"b-data": "state_default_b-data"},
                       managed={("team-b", "custom", "b-data")})
    assert result["booked_managed"] == 200 * 2**20 and result["booked_unmanaged"] == 0
