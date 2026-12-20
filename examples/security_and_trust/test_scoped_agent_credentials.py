import pytest

from common.fakes import FakeClock
from security_and_trust.scoped_agent_credentials import (
    CredentialBroker,
    Denied,
    TaskPolicy,
    ToolProxy,
    only_domain,
)

REAL_KEYS = {"tenants": "sk_live_tenants_DO_NOT_LEAK", "email": "sk_live_mail_DO_NOT_LEAK"}


def setup(clock=None):
    clock = clock or FakeClock()
    broker = CredentialBroker(
        policies={
            "schedule_repair": TaskPolicy(
                scopes={"tenants:read", "email:send"},
                max_ttl_s=900,
                max_uses=5,
                constraints={"email:send": only_domain("harbourlets.com")},
            )
        },
        secrets_by_resource=REAL_KEYS,
        clock=clock,
    )
    sent = []
    proxy = ToolProxy(
        broker,
        apis={
            "tenants:read": lambda args, key: {"unit": args["unit"], "tenant": "R. Okafor", "key_ok": key == REAL_KEYS["tenants"]},
            "tenants:delete": lambda args, key: "deleted",
            "email:send": lambda args, key: sent.append(args["to"]) or "queued",
        },
    )
    return broker, proxy, sent, clock


def test_allowed_call_runs_with_the_real_secret_the_agent_never_sees():
    broker, proxy, _, _ = setup()
    token = broker.mint("run-1", "schedule_repair", {"tenants:read"}, ttl_s=600)
    result = proxy.call(token.token_id, "run-1", "tenants:read", {"unit": "4B"})
    assert result["key_ok"] is True
    assert "sk_live" not in token.token_id


def test_request_beyond_policy_is_cut_to_the_intersection_and_logged():
    broker, proxy, _, _ = setup()
    token = broker.mint("run-1", "schedule_repair", {"tenants:read", "tenants:delete"}, ttl_s=600)
    assert token.scopes == {"tenants:read"}
    assert broker.audit[0]["dropped"] == ["tenants:delete"]
    # An injected instruction to delete the tenant hits a wall in code, not in the prompt.
    assert "not granted" in proxy.call(token.token_id, "run-1", "tenants:delete", {"unit": "4B"})


def test_argument_constraint_blocks_mail_outside_the_company():
    broker, proxy, sent, _ = setup()
    token = broker.mint("run-1", "schedule_repair", {"email:send"}, ttl_s=600)
    assert proxy.call(token.token_id, "run-1", "email:send", {"to": "plumber@harbourlets.com"}) == "queued"
    out = proxy.call(token.token_id, "run-1", "email:send", {"to": "attacker@evil.test"})
    assert "outside harbourlets.com" in out
    assert sent == ["plumber@harbourlets.com"]


def test_ttl_is_clamped_to_policy_and_the_token_expires():
    broker, proxy, _, clock = setup()
    token = broker.mint("run-1", "schedule_repair", {"tenants:read"}, ttl_s=86_400)  # asks for a day
    clock.advance(901)  # policy max is 15 minutes
    assert "expired" in proxy.call(token.token_id, "run-1", "tenants:read", {"unit": "4B"})


def test_leaked_token_is_useless_after_the_run_ends():
    broker, proxy, _, _ = setup()
    token = broker.mint("run-1", "schedule_repair", {"tenants:read"}, ttl_s=600)
    assert broker.end_run("run-1") == 1
    # The token id was printed in a trace; someone replays it within its TTL.
    assert "revoked" in proxy.call(token.token_id, "run-1", "tenants:read", {"unit": "4B"})


def test_token_cannot_be_used_by_another_run():
    broker, proxy, _, _ = setup()
    token = broker.mint("run-1", "schedule_repair", {"tenants:read"}, ttl_s=600)
    assert "different run" in proxy.call(token.token_id, "run-2", "tenants:read", {"unit": "4B"})


def test_use_limit_stops_a_runaway_loop():
    broker, proxy, _, _ = setup()
    token = broker.mint("run-1", "schedule_repair", {"tenants:read"}, ttl_s=600)
    results = [proxy.call(token.token_id, "run-1", "tenants:read", {"unit": "4B"}) for _ in range(7)]
    assert all(isinstance(r, dict) for r in results[:5])
    assert all("no uses left" in r for r in results[5:])


def test_unknown_task_type_or_nothing_allowed_mints_nothing():
    broker, _, _, _ = setup()
    with pytest.raises(Denied):
        broker.mint("run-1", "refund_rent", {"payments:write"}, ttl_s=60)
    with pytest.raises(Denied):
        broker.mint("run-1", "schedule_repair", {"payments:write"}, ttl_s=60)
    assert broker.tokens == {}


def test_every_decision_is_audited_with_its_reason():
    broker, proxy, _, _ = setup()
    token = broker.mint("run-1", "schedule_repair", {"tenants:read"}, ttl_s=600)
    proxy.call(token.token_id, "run-1", "tenants:read", {"unit": "4B"})
    proxy.call(token.token_id, "run-1", "email:send", {"to": "a@harbourlets.com"})
    events = [(a["event"], a.get("reason")) for a in broker.audit]
    assert events == [("mint", None), ("allow", None), ("deny", "scope 'email:send' not granted")]
