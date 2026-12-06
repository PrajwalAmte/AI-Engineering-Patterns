"""Durable LLM Job Queue.

Long model calls (document analysis, multi-step pipelines) run as jobs on a
worker, not inside the web request. Four rules keep those jobs from being
lost, run twice, or retried forever:

1. Claim atomically: one conditional update moves a job from queued to
   processing. Check-then-set lets two workers take the same job.
2. Every claim has a lease. A job processing longer than the stuck timeout
   was held by a worker that died; a watchdog puts it back in the queue.
   The job's own hard timeout is shorter than the stuck timeout, so a live
   job is never mistaken for a dead one.
3. Count attempts. A job that has crashed workers too many times is a poison
   job: fail it with a message instead of retrying forever.
4. Fence completions. Each claim gets a token; a worker whose lease was taken
   away can't overwrite the result of the attempt that replaced it.

The store here is in memory with a lock standing in for the database. In
production each method is one SQL statement (UPDATE ... WHERE status = ...
RETURNING, or SELECT ... FOR UPDATE SKIP LOCKED).
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from dataclasses import dataclass


@dataclass
class Job:
    id: str
    payload: dict
    status: str = "queued"  # queued | processing | done | failed
    attempts: int = 0
    claimed_at: float = 0.0
    token: int = 0  # fencing token: changes on every claim
    result: object = None
    error: str = ""


@dataclass(frozen=True)
class Claim:
    job: Job
    token: int


class JobQueue:
    def __init__(self, job_timeout_s: float = 120, stuck_after_s: float = 300, max_attempts: int = 3,
                 clock: Callable[[], float] = time.monotonic):
        if job_timeout_s >= stuck_after_s:
            raise ValueError("job timeout must be shorter than the stuck timeout, or live jobs get re-queued")
        self.job_timeout_s, self.stuck_after_s, self.max_attempts = job_timeout_s, stuck_after_s, max_attempts
        self.clock = clock
        self.jobs: dict[str, Job] = {}
        self._lock = threading.Lock()  # the database's job, in production

    def enqueue(self, job_id: str, payload: dict) -> None:
        with self._lock:
            self.jobs.setdefault(job_id, Job(job_id, payload))  # same id twice: one job

    def claim(self, job_id: str) -> Claim | None:
        """UPDATE jobs SET status='processing', attempts=attempts+1 WHERE id=? AND status='queued'"""
        with self._lock:
            job = self.jobs.get(job_id)
            if job is None or job.status != "queued":
                return None
            job.status, job.attempts, job.claimed_at = "processing", job.attempts + 1, self.clock()
            job.token += 1
            return Claim(job, job.token)

    def claim_next(self) -> Claim | None:
        for job_id in [j.id for j in self.jobs.values() if j.status == "queued"]:
            if claim := self.claim(job_id):
                return claim
        return None

    def complete(self, claim: Claim, result: object) -> bool:
        """Accepted only if this claim still owns the job."""
        with self._lock:
            job = claim.job
            if job.status != "processing" or job.token != claim.token:
                return False  # lease lost: another attempt owns this job now
            job.status, job.result = "done", result
            return True

    def fail(self, claim: Claim, error: str, retryable: bool = True) -> None:
        with self._lock:
            job = claim.job
            if job.token != claim.token or job.status != "processing":
                return
            if retryable and job.attempts < self.max_attempts:
                job.status = "queued"
            else:
                job.status, job.error = "failed", error

    def reap_stuck(self) -> list[str]:
        """Run on every poll cycle by every worker, not once at startup."""
        now, changed = self.clock(), []
        with self._lock:
            for job in self.jobs.values():
                if job.status == "processing" and now - job.claimed_at > self.stuck_after_s:
                    if job.attempts >= self.max_attempts:
                        job.status = "failed"
                        job.error = "This job stopped the worker several times and was not retried."
                    else:
                        job.status = "queued"
                    changed.append(job.id)
        return changed


def work_once(queue: JobQueue, handler: Callable[[dict], object]) -> str | None:
    """One iteration of a worker loop. Returns the job id it handled, if any."""
    queue.reap_stuck()
    claim = queue.claim_next()
    if claim is None:
        return None
    try:
        result = handler(claim.job.payload)
    except TimeoutError as exc:
        queue.fail(claim, f"timed out: {exc}")
    except ValueError as exc:
        queue.fail(claim, f"invalid input: {exc}", retryable=False)  # retrying won't help
    else:
        queue.complete(claim, result)
    return claim.job.id
