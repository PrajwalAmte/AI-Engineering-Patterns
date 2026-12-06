import threading

import pytest

from common.fakes import FakeClock
from reliability.durable_llm_job_queue import JobQueue, work_once


def make(**kw):
    clock = FakeClock()
    return JobQueue(job_timeout_s=60, stuck_after_s=120, max_attempts=3, clock=clock, **kw), clock


def test_only_one_of_many_concurrent_workers_gets_a_job():
    q, _ = make()
    q.enqueue("doc-1", {"pages": 3})
    winners, barrier = [], threading.Barrier(20)

    def worker():
        barrier.wait()
        if q.claim("doc-1"):
            winners.append(1)

    threads = [threading.Thread(target=worker) for _ in range(20)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(winners) == 1


def test_enqueueing_the_same_id_twice_makes_one_job():
    q, _ = make()
    q.enqueue("doc-1", {})
    q.enqueue("doc-1", {})
    assert len(q.jobs) == 1


def test_a_job_held_by_a_dead_worker_is_requeued_and_finished():
    q, clock = make()
    q.enqueue("doc-1", {})
    q.claim("doc-1")  # worker claims, then the process dies
    clock.advance(121)
    assert work_once(q, lambda p: "summary") == "doc-1"
    assert q.jobs["doc-1"].status == "done" and q.jobs["doc-1"].attempts == 2


def test_a_live_job_is_not_mistaken_for_a_stuck_one():
    q, clock = make()
    q.enqueue("doc-1", {})
    q.claim("doc-1")
    clock.advance(90)  # past the job timeout, inside the stuck timeout
    assert q.reap_stuck() == []


def test_poison_job_fails_with_a_message_instead_of_looping():
    q, clock = make()
    q.enqueue("doc-1", {})
    for _ in range(3):
        q.claim("doc-1")
        clock.advance(121)  # crashes the worker every time
        q.reap_stuck()
    job = q.jobs["doc-1"]
    assert job.status == "failed" and "was not retried" in job.error and job.attempts == 3


def test_a_worker_that_lost_its_lease_cannot_overwrite_the_result():
    q, clock = make()
    q.enqueue("doc-1", {})
    slow = q.claim("doc-1")
    clock.advance(121)
    q.reap_stuck()
    fast = q.claim("doc-1")
    assert q.complete(fast, "fresh result")
    assert not q.complete(slow, "stale result")
    assert q.jobs["doc-1"].result == "fresh result"


def test_timeouts_are_retried():
    q, _ = make()
    q.enqueue("slow", {})

    def times_out(payload):
        raise TimeoutError("model call took too long")

    work_once(q, times_out)
    assert q.jobs["slow"].status == "queued" and q.jobs["slow"].attempts == 1


def test_invalid_input_fails_immediately():
    q, _ = make()
    q.enqueue("bad", {})

    def rejects(payload):
        raise ValueError("empty document")

    work_once(q, rejects)
    assert q.jobs["bad"].status == "failed" and q.jobs["bad"].attempts == 1


def test_misconfigured_timeouts_are_refused():
    with pytest.raises(ValueError):
        JobQueue(job_timeout_s=300, stuck_after_s=120)
