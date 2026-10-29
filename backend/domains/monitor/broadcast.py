"""
One reader of Incus for every page that watches (ADR 0016): a thread in the web process starts
with the first watcher, hands each item to every watcher's queue, keeps the last few for a page
that opens late, and stops a while after the last watcher leaves. Nothing is stored.

The monitor's sampler and the event feed are the two readers; each writes its `loop()`, which
returns when `idle()` says so.
"""

import queue
import threading
import time

from infrastructure.database import db


class Broadcast:
    thread_name = "corral-broadcast"

    def __init__(self, app):
        self.app = app
        self.lock = threading.Lock()
        self.history: list[dict] = []
        self.watchers: set[queue.Queue] = set()
        self.thread: threading.Thread | None = None
        self.last_watched = time.monotonic()
        self.stopping = threading.Event()

    # The subclass's module constants, read on each call so a test can change them.
    def keep(self) -> int:
        raise NotImplementedError

    def idle_after(self) -> float:
        raise NotImplementedError

    def join_timeout(self) -> float:
        raise NotImplementedError

    def loop(self) -> None:
        raise NotImplementedError

    # -- watchers ---------------------------------------------------------------------------

    def watch(self) -> tuple[queue.Queue, list[dict]]:
        q: queue.Queue = queue.Queue(maxsize=10)
        with self.lock:
            self.watchers.add(q)
            self.last_watched = time.monotonic()
            history = list(self.history)
            self._start()
        return q, history

    def leave(self, q: queue.Queue) -> None:
        with self.lock:
            self.watchers.discard(q)
            self.last_watched = time.monotonic()

    def snapshot(self) -> list[dict]:
        """The history, and a reason to keep reading a while."""
        with self.lock:
            self.last_watched = time.monotonic()
            self._start()
            return list(self.history)

    def _start(self) -> None:
        if self.thread is None or not self.thread.is_alive():
            self.thread = threading.Thread(target=self._run, name=self.thread_name, daemon=True)
            self.thread.start()

    # -- the thread -------------------------------------------------------------------------

    def stop(self) -> None:
        """Stop now (shutdown, tests)."""
        self.stopping.set()
        thread = self.thread
        if thread is not None:
            thread.join(timeout=self.join_timeout())

    def idle(self) -> bool:
        if self.stopping.is_set():
            return True
        with self.lock:
            return not self.watchers and time.monotonic() - self.last_watched > self.idle_after()

    def _run(self) -> None:
        with self.app.app_context():
            try:
                self.loop()
            finally:
                # End any transaction a read opened: a thread that keeps one open holds locks for
                # as long as it lives (it blocked a TRUNCATE).
                db.session.remove()
        with self.lock:
            self.thread = None

    def publish(self, item: dict) -> None:
        with self.lock:
            self.history.append(item)
            del self.history[:-self.keep()]
            watchers = list(self.watchers)
        for q in watchers:
            try:
                q.put_nowait(item)
            except queue.Full:
                pass      # a slow page skips an item rather than holding the reader
