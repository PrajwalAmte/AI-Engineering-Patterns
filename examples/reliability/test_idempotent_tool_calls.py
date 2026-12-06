import pytest

from reliability.idempotent_tool_calls import IdempotentExecutor, KeyReuse, NeedsReconciliation, make_key


class FakeEmailAPI:
    """Like most payment and messaging APIs: an idempotency key makes a resend a no-op."""

    def __init__(self, honour_keys=True):
        self.sent, self.seen, self.honour_keys = [], {}, honour_keys

    def send(self, args, key):
        if self.honour_keys and key in self.seen:
            return self.seen[key]
        self.sent.append(args["to"])
        receipt = f"msg-{len(self.sent)}"
        self.seen[key] = receipt
        return receipt


def executor(api, dedupes=True):
    return IdempotentExecutor(
        tools={"send_email": api.send, "lookup_order": lambda args, key: {"status": "shipped"}},
        side_effecting={"send_email"},
        downstream_dedupes={"send_email"} if dedupes else set(),
    )


EMAIL = {"to": "ana@example.com", "subject": "Your refund", "body": "Done."}


def test_retrying_a_completed_call_returns_the_same_result_without_resending():
    api = FakeEmailAPI()
    ex = executor(api)
    first = ex.call("run-1", "send_email", EMAIL)
    second = ex.call("run-1", "send_email", dict(reversed(list(EMAIL.items()))))  # same args, other key order
    assert first == second == "msg-1"
    assert api.sent == ["ana@example.com"]


def test_a_different_run_is_a_different_action():
    api = FakeEmailAPI()
    ex = executor(api)
    ex.call("run-1", "send_email", EMAIL)
    ex.call("run-2", "send_email", EMAIL)
    assert len(api.sent) == 2


def test_nonce_allows_an_intentional_repeat_in_the_same_run():
    api = FakeEmailAPI()
    ex = executor(api)
    ex.call("run-1", "send_email", EMAIL, nonce="reminder-day-1")
    ex.call("run-1", "send_email", EMAIL, nonce="reminder-day-2")
    assert len(api.sent) == 2


def test_crash_after_sending_is_absorbed_by_the_downstream_key():
    api = FakeEmailAPI()
    ex = executor(api)

    def send_then_die(args, key):
        api.send(args, key)  # the email goes out...
        raise SystemExit("process killed")  # ...and we die before recording "done"

    ex.tools["send_email"] = send_then_die
    with pytest.raises(SystemExit):
        ex.call("run-1", "send_email", EMAIL)
    assert ex.store[make_key("run-1", "send_email", EMAIL)].state == "started"

    ex.tools["send_email"] = api.send  # restarted process retries with the same key
    assert ex.call("run-1", "send_email", EMAIL) == "msg-1"
    assert api.sent == ["ana@example.com"]


def test_crash_mid_call_without_downstream_dedupe_is_held_not_repeated():
    api = FakeEmailAPI(honour_keys=False)
    ex = executor(api, dedupes=False)

    def crash(args, key):
        raise SystemExit("process killed")  # not an ordinary exception: no "failed" record

    ex.tools["send_email"] = crash
    with pytest.raises(SystemExit):
        ex.call("run-1", "send_email", EMAIL)
    ex.tools["send_email"] = api.send
    with pytest.raises(NeedsReconciliation):
        ex.call("run-1", "send_email", EMAIL)
    assert api.sent == []


def test_a_clean_failure_can_be_retried():
    api = FakeEmailAPI()
    ex = executor(api)
    attempts = []

    def flaky(args, key):
        attempts.append(key)
        if len(attempts) == 1:
            raise ConnectionRefusedError("503")
        return api.send(args, key)

    ex.tools["send_email"] = flaky
    with pytest.raises(ConnectionRefusedError):
        ex.call("run-1", "send_email", EMAIL)
    assert ex.call("run-1", "send_email", EMAIL) == "msg-1"
    assert attempts[0] == attempts[1]  # same key both times


def test_explicit_key_reused_with_different_arguments_is_refused():
    ex = executor(FakeEmailAPI())
    ex.call("run-1", "send_email", EMAIL, key="refund-email-order-42")
    with pytest.raises(KeyReuse):
        ex.call("run-1", "send_email", {**EMAIL, "to": "someone-else@example.com"}, key="refund-email-order-42")


def test_read_only_tools_bypass_the_ledger():
    ex = executor(FakeEmailAPI())
    ex.call("run-1", "lookup_order", {"id": 1})
    ex.call("run-1", "lookup_order", {"id": 1})
    assert ex.executions == 2 and ex.store == {}
