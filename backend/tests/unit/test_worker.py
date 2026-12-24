"""Which worker keeps the schedule, and that a turn that breaks does not end it."""

import contextlib

import pytest
import worker

from domains.backups import clock


class _App:
    app_context = staticmethod(contextlib.nullcontext)


@pytest.fixture
def started(monkeypatch):
    """The threads that `main` starts, by the function they run."""
    names = []

    class Thread:
        def __init__(self, target, **_):
            self.start = lambda: names.append(target.__name__)

    class Worker:
        def __init__(self, *_, **__):
            self.work = lambda with_scheduler: None
    monkeypatch.setattr(worker, "create_app", _App)
    monkeypatch.setattr(worker, "connection", lambda app: None)
    monkeypatch.setattr(worker, "Queue", lambda name, connection: name)
    monkeypatch.setattr(worker, "SimpleWorker", Worker)
    monkeypatch.setattr(worker.threading, "Thread", Thread)
    monkeypatch.setattr(worker.db, "session", contextlib.nullcontext())
    monkeypatch.setattr(worker.db.session, "remove", lambda: None, raising=False)
    return names


@pytest.mark.parametrize("argv, keeps", [([], True), (["operations"], True), (["long"], False)])
def test_only_the_worker_of_operations_keeps_the_schedule(started, argv, keeps):
    worker.main(argv)
    assert ("_keep_schedule" in started) is keeps and "_resume_after_restart" in started


def test_a_turn_that_breaks_is_followed_by_the_next(monkeypatch):
    turns, slept = [], []

    class Clock:
        def turn(self, now):
            assert now.tzinfo is not None
            turns.append(now)
            raise RuntimeError("the database went away")

    def sleep(seconds):
        slept.append(seconds)
        if len(slept) == 3:
            raise SystemExit
    monkeypatch.setattr(clock, "Clock", Clock)
    monkeypatch.setattr(worker.time, "sleep", sleep)
    monkeypatch.setattr(worker.db, "session", contextlib.nullcontext())
    monkeypatch.setattr(worker.db.session, "remove", lambda: None, raising=False)
    with pytest.raises(SystemExit):
        worker._keep_schedule(_App())
    assert len(turns) == 3 and set(slept) == {clock.TURN}
