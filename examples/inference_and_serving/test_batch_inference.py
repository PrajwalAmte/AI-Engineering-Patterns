import random

from inference_and_serving.batch_inference import chunk, run


class FakeBatchAPI:
    """Ends after a few polls, returns results shuffled, and fails what `script` says to."""

    def __init__(self, script=None, polls=2, seed=0):
        self.script = script or {}  # custom_id -> list of outcomes per attempt ("ok", "expired", "invalid", "lost")
        self.polls, self.rng = polls, random.Random(seed)
        self.batches, self.attempts, self.status_calls = {}, {}, 0

    def submit(self, requests):
        batch_id = f"b{len(self.batches)}"
        self.batches[batch_id] = [requests, self.polls]
        return batch_id

    def status(self, batch_id):
        self.status_calls += 1
        self.batches[batch_id][1] -= 1
        return "ended" if self.batches[batch_id][1] <= 0 else "in_progress"

    def results(self, batch_id):
        out = []
        for r in self.batches[batch_id][0]:
            cid = r["custom_id"]
            n = self.attempts.get(cid, 0)
            self.attempts[cid] = n + 1
            outcomes = self.script.get(cid, ["ok"])
            outcome = outcomes[min(n, len(outcomes) - 1)]
            if outcome == "ok":
                out.append({"custom_id": cid, "type": "succeeded", "output": f"label for {r['params']['text']}"})
            elif outcome == "expired":
                out.append({"custom_id": cid, "type": "expired"})
            elif outcome == "invalid":
                out.append({"custom_id": cid, "type": "errored", "error": "invalid_request"})
            # "lost": no result line at all
        self.rng.shuffle(out)
        return out


JOBS = {f"ticket-{i}": {"text": f"ticket {i}"} for i in range(10)}


def test_results_are_matched_by_id_not_position():
    report = run(JOBS, FakeBatchAPI())
    assert report.succeeded["ticket-7"] == "label for ticket 7"
    assert len(report.succeeded) == 10 and report.failed == {}


def test_only_retryable_failures_are_resubmitted():
    api = FakeBatchAPI(script={"ticket-1": ["expired", "ok"], "ticket-2": ["invalid"]})
    report = run(JOBS, api)
    assert report.succeeded["ticket-1"] == "label for ticket 1"
    assert report.failed == {"ticket-2": "not retried: invalid_request"}
    assert api.attempts["ticket-2"] == 1 and api.attempts["ticket-1"] == 2
    assert api.attempts["ticket-3"] == 1  # successes are never resubmitted


def test_a_request_with_no_result_is_treated_as_lost_and_retried():
    api = FakeBatchAPI(script={"ticket-4": ["lost", "ok"]})
    assert "ticket-4" in run(JOBS, api).succeeded


def test_retries_are_bounded():
    api = FakeBatchAPI(script={"ticket-5": ["expired"]})
    report = run(JOBS, api, max_rounds=3)
    assert report.rounds == 3 and api.attempts["ticket-5"] == 3
    assert report.failed["ticket-5"].startswith("retryable")


def test_rerunning_with_a_checkpoint_skips_finished_work():
    first = run(JOBS, FakeBatchAPI(script={"ticket-9": ["invalid"]}))
    api = FakeBatchAPI()
    second = run(JOBS, api, done=first.succeeded)
    assert set(api.attempts) == {"ticket-9"}
    assert len(second.succeeded) == 10


def test_batches_respect_count_and_size_limits():
    requests = [{"custom_id": str(i), "params": {"text": "x" * 40}} for i in range(25)]
    by_count = chunk(requests, max_requests=10, max_bytes=10**9, size=lambda r: 100)
    by_bytes = chunk(requests, max_requests=10**6, max_bytes=450, size=lambda r: 100)
    assert [len(b) for b in by_count] == [10, 10, 5]
    assert all(len(b) <= 4 for b in by_bytes) and sum(map(len, by_bytes)) == 25


def test_polls_until_the_batch_ends():
    api = FakeBatchAPI(polls=4)
    waits = []
    run({"a": {"text": "a"}}, api, wait=lambda: waits.append(1))
    assert len(waits) == 3 and api.status_calls == 4
