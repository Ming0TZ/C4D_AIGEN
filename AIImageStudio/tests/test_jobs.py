import threading
import time
import unittest

from imgstudio.jobs import JobRunner


def wait_for(runner, kinds=("done", "error"), timeout=5.0):
    events = []
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        events += runner.drain()
        if any(e[0] in kinds for e in events):
            return events
        time.sleep(0.01)
    raise AssertionError("job did not finish: %r" % events)


class JobRunnerTest(unittest.TestCase):
    def test_logs_arrive_in_order_then_done(self):
        runner = JobRunner()

        def job(log, cancel, a, b):
            log("one")
            log("two")
            return a + b

        runner.start(job, 2, 3)
        events = wait_for(runner)
        self.assertEqual(events, [("log", "one"), ("log", "two"), ("done", 5)])
        self.assertFalse(runner.running())

    def test_exception_becomes_one_error_event(self):
        runner = JobRunner()

        def job(log, cancel):
            raise ValueError("boom")

        runner.start(job)
        events = wait_for(runner)
        errors = [e for e in events if e[0] == "error"]
        self.assertEqual(len(errors), 1)
        self.assertIn("ValueError: boom", errors[0][1])
        self.assertFalse(any(e[0] == "done" for e in events))

    def test_cancel_sets_the_event_seen_by_the_job(self):
        runner = JobRunner()
        started = threading.Event()

        def job(log, cancel):
            started.set()
            return cancel.wait(5)

        runner.start(job)
        started.wait(5)
        self.assertTrue(runner.running())
        runner.cancel()
        self.assertTrue(runner.cancelled())
        self.assertEqual(wait_for(runner)[-1], ("done", True))

    def test_only_one_job_at_a_time_and_restart_after_finish(self):
        runner = JobRunner()
        release = threading.Event()
        runner.start(lambda log, cancel: release.wait(5))
        with self.assertRaises(RuntimeError):
            runner.start(lambda log, cancel: None)
        release.set()
        wait_for(runner)
        runner.start(lambda log, cancel: "again")
        self.assertEqual(wait_for(runner)[-1], ("done", "again"))
        self.assertFalse(runner.cancelled())

    def test_elapsed(self):
        now = [100.0]
        runner = JobRunner(clock=lambda: now[0])
        self.assertEqual(runner.elapsed(), 0.0)
        release = threading.Event()
        runner.start(lambda log, cancel: release.wait(5))
        now[0] = 112.5
        self.assertEqual(runner.elapsed(), 12.5)
        release.set()
        wait_for(runner)


if __name__ == "__main__":
    unittest.main()
