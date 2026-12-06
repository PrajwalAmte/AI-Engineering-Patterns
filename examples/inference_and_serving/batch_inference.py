"""Batch Inference.

Work nobody is waiting on (nightly classification, backfills, eval runs,
bulk extraction) goes through the provider's batch endpoint: submit many
requests at once, collect results hours later, pay a large discount.

The model part is easy. The engineering is around it:
- every request has a stable custom_id, results come back in any order and
  are matched by id, never by position;
- batches respect the provider's size limits;
- a checkpoint of finished ids makes re-running the job skip done work;
- only retryable failures and expired requests are resubmitted, a bounded
  number of rounds; invalid requests are reported, not retried forever.

`BatchAPI` is the provider surface (submit, status, results). Wire it to the
real batch endpoint; the tests use a fake that shuffles and fails things.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from typing import Protocol


class BatchAPI(Protocol):
    def submit(self, requests: list[dict]) -> str: ...  # each request: {"custom_id", "params"}
    def status(self, batch_id: str) -> str: ...  # "in_progress" | "ended"
    def results(self, batch_id: str) -> Iterable[dict]: ...  # {"custom_id", "type", "output"|"error"}


RETRYABLE = {"expired", "overloaded", "server_error", "rate_limited"}


@dataclass
class Report:
    succeeded: dict[str, object] = field(default_factory=dict)
    failed: dict[str, str] = field(default_factory=dict)  # custom_id -> reason
    rounds: int = 0
    batches: int = 0


def chunk(requests: list[dict], max_requests: int, max_bytes: int, size: Callable[[dict], int]) -> list[list[dict]]:
    batches, current, current_bytes = [], [], 0
    for r in requests:
        n = size(r)
        if current and (len(current) >= max_requests or current_bytes + n > max_bytes):
            batches.append(current)
            current, current_bytes = [], 0
        current.append(r)
        current_bytes += n
    if current:
        batches.append(current)
    return batches


def run(
    jobs: dict[str, dict],  # custom_id -> request params
    api: BatchAPI,
    done: dict[str, object] | None = None,  # checkpoint from a previous run, persisted by the caller
    wait: Callable[[], None] = lambda: None,  # sleep between polls; injected so tests don't sleep
    max_rounds: int = 3,
    max_requests: int = 10_000,
    max_bytes: int = 100_000_000,
    size: Callable[[dict], int] = lambda r: len(repr(r)),
) -> Report:
    report = Report(succeeded=dict(done or {}))
    pending = {cid: params for cid, params in jobs.items() if cid not in report.succeeded}

    while pending and report.rounds < max_rounds:
        report.rounds += 1
        requests = [{"custom_id": cid, "params": params} for cid, params in pending.items()]
        retry: dict[str, dict] = {}
        for batch in chunk(requests, max_requests, max_bytes, size):
            batch_id = api.submit(batch)
            report.batches += 1
            while api.status(batch_id) != "ended":
                wait()
            seen = set()
            for result in api.results(batch_id):  # any order: key by custom_id
                cid = result["custom_id"]
                seen.add(cid)
                if result["type"] == "succeeded":
                    report.succeeded[cid] = result["output"]
                    report.failed.pop(cid, None)
                elif result["type"] in RETRYABLE or result.get("error") in RETRYABLE:
                    retry[cid] = pending[cid]
                    report.failed[cid] = f"retryable: {result.get('error', result['type'])}"
                else:
                    report.failed[cid] = f"not retried: {result.get('error', result['type'])}"
            for item in batch:  # a request with no result at all is treated as lost and retried
                if item["custom_id"] not in seen:
                    retry[item["custom_id"]] = item["params"]
                    report.failed[item["custom_id"]] = "retryable: no result returned"
        pending = retry
    return report
