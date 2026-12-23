"""Cron expressions in a time zone, around the changes of its clocks (ADR 0020)."""

from datetime import UTC, datetime
from zoneinfo import ZoneInfo

import pytest

from infrastructure import host_time
from shared import cron

MADRID, SANTIAGO = ZoneInfo("Europe/Madrid"), ZoneInfo("America/Santiago")


def due(expression, zone, start, count):
    """The due times after `start`, as the zone's clocks show them."""
    moment, found = start, []
    for _ in range(count):
        moment = cron.next_after(expression, moment, zone)
        found.append(moment.astimezone(zone).isoformat())
        assert cron.latest_until(expression, moment, zone) == moment
    return found


@pytest.mark.parametrize("expression, zone, start, expected", [
    # Madrid, 2027-10-31: 03:00+02 is 02:00+01, and 02:30 comes twice.
    ("30 2 * * *", MADRID, datetime(2027, 10, 30, 12), [
        "2027-10-31T02:30:00+02:00", "2027-11-01T02:30:00+01:00"]),
    ("0 * * * *", MADRID, datetime(2027, 10, 30, 23, 30), [
        "2027-10-31T02:00:00+02:00", "2027-10-31T03:00:00+01:00"]),
    # Madrid, 2027-03-28: 02:00+01 is 03:00+02, and there is no 02:30.
    ("30 2 * * *", MADRID, datetime(2027, 3, 27, 12), [
        "2027-03-28T03:30:00+02:00", "2027-03-29T02:30:00+02:00"]),
    # At 03:15 of that day the moved one is still to come.
    ("30 2 * * *", MADRID, datetime(2027, 3, 28, 1, 15), ["2027-03-28T03:30:00+02:00"]),
    # 02:00 and 03:00 are one moment that night, and 03:00 comes before the moved 02:30.
    ("*/30 * * * *", MADRID, datetime(2027, 3, 28, 0, 10), [
        "2027-03-28T01:30:00+01:00", "2027-03-28T03:00:00+02:00", "2027-03-28T03:30:00+02:00",
        "2027-03-28T04:00:00+02:00"]),
    # Lord Howe, 2027-10-03: half an hour, and 02:15 becomes 02:45, after 02:30.
    ("15,30 2 * * *", ZoneInfo("Australia/Lord_Howe"), datetime(2027, 10, 2, 14), [
        "2027-10-03T02:30:00+11:00", "2027-10-03T02:45:00+11:00"]),
    # Santiago, 2027-09-05: midnight does not exist.
    ("0 0 * * *", SANTIAGO, datetime(2027, 9, 4, 12), [
        "2027-09-05T01:00:00-03:00", "2027-09-06T00:00:00-03:00"]),
    ("0 3 * * *", ZoneInfo("America/La_Paz"), datetime(2027, 1, 1, 7), [
        "2027-01-02T03:00:00-04:00"]),
    ("0 5 * * 0", MADRID, datetime(2027, 1, 1), ["2027-01-03T05:00:00+01:00"]),
    ("0 5 * * 7", MADRID, datetime(2027, 1, 1), ["2027-01-03T05:00:00+01:00"]),
])
def test_due_times_around_a_change_of_clocks(expression, zone, start, expected):
    assert due(expression, zone, start.replace(tzinfo=UTC), len(expected)) == expected


def test_the_last_due_time_is_the_one_just_past():
    zone = MADRID
    assert cron.latest_until("0 3 * * *", datetime(2027, 1, 4, 1, 59, 59, tzinfo=UTC), zone) \
        == datetime(2027, 1, 3, 2, tzinfo=UTC)
    # 02:10+01, after the second 02:00: the half hours of the repeated one were not due again.
    assert cron.latest_until("*/30 * * * *", datetime(2027, 10, 31, 1, 10, tzinfo=UTC), zone) \
        == datetime(2027, 10, 31, 0, 30, tzinfo=UTC)


@pytest.mark.parametrize("expression, why", [
    ("0 3 * * *", None), ("*/5 0-6,22 1 1-12/2 1-5", None), ("0 0 29 2 *", None),
    ("0 0 31 2 *", "never happens"), ("0 0 30,31 2 *", "never happens"),
    ("60 * * * *", "out of range"), ("*/0 * * * *", "out of range"), ("* * * * 8", "out of range"),
    ("@daily", "five fields"), ("0 3 * *", "five fields"), ("0 3 * * * *", "five fields"),
    ("0 3 L * *", "five fields"), ("0 3 * * mon", "five fields")])
def test_what_can_be_a_schedule(expression, why):
    problem = cron.problem(expression)
    assert problem is None if why is None else why in problem


# -- the host's zone ------------------------------------------------------------------------------

@pytest.fixture
def host(tmp_path, monkeypatch):
    monkeypatch.delenv("TZ", raising=False)
    monkeypatch.setattr(host_time, "_LOCALTIME", str(tmp_path / "localtime"))
    monkeypatch.setattr(host_time, "_TIMEZONE", str(tmp_path / "timezone"))
    return tmp_path


def test_the_hosts_zone_is_read_again_each_time(host):
    link = host / "localtime"
    link.symlink_to("/usr/share/zoneinfo/America/La_Paz")
    assert host_time.zone().key == "America/La_Paz"
    link.unlink()
    link.symlink_to("/usr/share/zoneinfo/Europe/Madrid")
    assert host_time.zone().key == "Europe/Madrid"


def test_a_host_that_names_its_zone_elsewhere_or_nowhere(host, monkeypatch):
    (host / "localtime").write_bytes(b"TZif, a copy and not a link")
    assert host_time.zone().key == "UTC"
    (host / "timezone").write_text("Europe/Madrid\n")
    assert host_time.zone().key == "Europe/Madrid"
    monkeypatch.setenv("TZ", ":America/Santiago")
    assert host_time.zone().key == "America/Santiago"
    monkeypatch.setenv("TZ", "CET-1CEST,not/a zone")
    assert host_time.zone().key == "Europe/Madrid"
