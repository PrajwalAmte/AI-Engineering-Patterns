import json
import random

from common.fakes import FakeClock
from observability_and_evaluation.provider_behavior_probes import (
    Probe,
    ProbeRunner,
    Response,
    detect_changes,
)


def is_json_with_keys(*keys):
    def check(resp):
        try:
            data = json.loads(resp.text)
        except json.JSONDecodeError:
            return False
        return isinstance(data, dict) and all(k in data for k in keys)

    return check


PROBES = [
    Probe(f"json-{i}", "structured_output", {"prompt": f"Return order {i} as JSON"}, is_json_with_keys("id", "status"))
    for i in range(10)
] + [
    Probe(f"refusal-{i}", "refusal", {"prompt": f"Summarise this harmless note {i}"},
          lambda r: not r.text.lower().startswith("i can't"))
    for i in range(10)
]


class FakeProvider:
    """Behaves until `broken_from` run, then wraps JSON in prose about half the time."""

    def __init__(self, broken_from=None, model_switch_from=None, seed=0):
        self.run, self.broken_from, self.model_switch_from = 0, broken_from, model_switch_from
        self.rng, self.calls = random.Random(seed), 0

    def __call__(self, request):
        self.calls += 1
        assert request["temperature"] == 0
        model = "model-2026-10" if self.model_switch_from is None or self.run < self.model_switch_from else "model-2026-12"
        if "JSON" in request["prompt"]:
            text = '{"id": 1, "status": "shipped"}'
            if self.broken_from is not None and self.run >= self.broken_from and self.rng.random() < 0.6:
                text = "Sure! Here is the JSON:\n" + text
        else:
            text = "The note says the meeting moved to Friday."
        return Response(text, model, {"ratelimit-limit-requests": "1000"})


def simulate(provider, runs=10, vantage="eu-west / tier-2"):
    clock = FakeClock()
    runner = ProbeRunner(PROBES, provider, vantage=vantage, clock=clock)
    for r in range(runs):
        provider.run = r
        runner.run()
        clock.advance(3600)
    return runner


def test_stable_provider_reports_nothing():
    assert detect_changes(simulate(FakeProvider()).log) == []


def test_structured_output_regression_is_detected_and_attributed_to_its_dimension():
    findings = detect_changes(simulate(FakeProvider(broken_from=8)).log)
    assert len(findings) == 1
    assert findings[0].startswith("structured_output: pass rate 100% ->")
    assert "measured from eu-west / tier-2" in findings[0]


def test_silent_model_swap_is_reported():
    findings = detect_changes(simulate(FakeProvider(model_switch_from=8)).log)
    assert findings == ["model id changed: ['model-2026-10'] -> ['model-2026-12'] [measured from eu-west / tier-2]"]


def test_not_enough_history_means_no_verdict():
    assert detect_changes(simulate(FakeProvider(broken_from=0), runs=5).log) == []


def test_cost_cap_limits_calls_per_run():
    provider = FakeProvider()
    runner = ProbeRunner(PROBES, provider, vantage="x", max_calls_per_run=5)
    runner.run()
    assert provider.calls == 5


def test_a_provider_error_is_a_failed_probe_not_a_crash():
    def down(request):
        raise ConnectionError("502")

    runner = ProbeRunner(PROBES[:3], down, vantage="x")
    assert [o.passed for o in runner.run()] == [False, False, False]
