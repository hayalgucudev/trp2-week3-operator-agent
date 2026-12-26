"""Worker retries a job hit by a network fault (run 01a2b054 lost p1's pilot mail to one read timeout)."""
import runtime, worldclient


class FakeStore:
    def __init__(self, stopped=False):
        self.stopped, self.sql = stopped, []

    def is_stopped(self, run_id):
        return self.stopped

    def q(self, sql, *a):
        self.sql.append((sql, a))
        return []


def worker(fails, exc, stopped=False):
    w = runtime.Worker()
    w.store, w.logs = FakeStore(stopped), []
    w.log = lambda **k: w.logs.append(k)
    w.RETRY_WAITS = (0, 0)
    calls = []
    def ev(ek):
        calls.append(ek)
        if len(calls) <= fails:
            raise exc
    w._event = ev
    return w, calls


def test_timeout_is_retried_then_succeeds():
    w, calls = worker(1, TimeoutError("The read operation timed out"))
    w.run_job("event", "run1:p1-mail")
    assert len(calls) == 2
    assert [l["event"] for l in w.logs] == ["worker_retry"]


def test_http_502_retried_at_most_twice_then_marked_failed():
    w, calls = worker(9, worldclient.MCPError("HTTP 502: bad gateway"))
    w.run_job("event", "run1:p1-mail")
    assert len(calls) == 3
    assert [l["event"] for l in w.logs] == ["worker_retry", "worker_retry", "worker_error"]
    assert any("state='failed'" in s for s, _ in w.store.sql)


def test_bug_is_not_retried():
    w, calls = worker(9, KeyError("lead"))
    w.run_job("event", "run1:p1-mail")
    assert len(calls) == 1 and w.logs[-1]["event"] == "worker_error"


def test_no_retry_after_stop():
    w, calls = worker(9, TimeoutError("t"), stopped=True)
    w.run_job("event", "run1:p1-mail")
    assert len(calls) == 1


def test_world_4xx_not_retried():
    w, calls = worker(9, worldclient.MCPError("HTTP 400: bad args"))
    w.run_job("event", "run1:x")
    assert len(calls) == 1
