"""Runs one blocking job at a time on a worker thread; the dialog's timer drains its events on the main thread.

The worker must never call the c4d module.
"""
import queue
import threading
import time
import traceback


class JobRunner:
    def __init__(self, clock=time.monotonic):
        self._clock = clock
        self._events = queue.Queue()
        self._cancel = threading.Event()
        self._active = False
        self._started = None

    def start(self, fn, *args):
        if self._active:
            raise RuntimeError("已有任务在运行")
        self._active = True
        self._cancel = threading.Event()
        self._started = self._clock()
        cancel, events = self._cancel, self._events

        def log(item):
            events.put(("log", item))

        def run():
            try:
                final = ("done", fn(log, cancel, *args))
            except Exception as exc:
                events.put(("log", traceback.format_exc().rstrip()))
                final = ("error", "%s: %s" % (type(exc).__name__, exc))
            # Cleared before the final event is queued, so whoever sees "done" can start the next job at once.
            self._active = False
            events.put(final)

        threading.Thread(target=run, name="AIImageStudioJob", daemon=True).start()

    def running(self):
        return self._active

    def cancel(self):
        self._cancel.set()

    def cancelled(self):
        return self._cancel.is_set()

    def elapsed(self):
        return 0.0 if self._started is None else self._clock() - self._started

    def drain(self):
        events = []
        while True:
            try:
                events.append(self._events.get_nowait())
            except queue.Empty:
                return events
