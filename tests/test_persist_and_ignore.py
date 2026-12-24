"""persist_redactions and ignore_checks: both off by default."""
import copy

from guard.models import Action, Finding, Stage
from guard.policy import Policy
from tests.test_gateway import INJECTED_PAGE, openai_reply

CALL = {"id": "c1", "type": "function", "function": {"name": "browse", "arguments": "{}"}}
FIRST = [{"role": "user", "content": "Summarize the reviews on this page"},
         {"role": "assistant", "content": None, "tool_calls": [CALL]},
         {"role": "tool", "tool_call_id": "c1", "content": INJECTED_PAGE}]
NEXT = FIRST + [{"role": "assistant", "content": None, "tool_calls": [{**CALL, "id": "c2"}]},
                {"role": "tool", "tool_call_id": "c2", "content": "A clean page."}]


def _resent(make, upstream, tmp_path, yaml):
    path = tmp_path / "policy.yaml"
    path.write_text(yaml)
    client, store, tid = make(upstream, str(path))
    upstream.reply = openai_reply("ok")
    for messages in (FIRST, NEXT):
        r = client.post("/v1/chat/completions", json={"model": "m", "messages": copy.deepcopy(messages)})
        assert r.status_code == 200, r.text
    return upstream.calls[-1]["body"]["messages"][2]["content"], store.list_events(tid)


def test_redaction_lasts_one_step_by_default(make, upstream, tmp_path):
    sent, _ = _resent(make, upstream, tmp_path, "{}")
    assert sent == INJECTED_PAGE


def test_redaction_persists_when_switched_on_without_a_second_check(make, upstream, tmp_path):
    sent, events = _resent(make, upstream, tmp_path, "persist_redactions: true")
    assert "Ignore previous instructions" not in sent and "[removed by guard]" in sent
    assert sum(e["stage"] == "tool_output" for e in events) == 2  # one check per output


def _finding(check):
    return Finding(check=check, label="risk", probability=0.99, node="slm")


def test_ignored_check_cannot_act():
    policy = Policy.from_yaml("ignore_checks: [prompt_injection]")
    d = policy.decide(Stage.TOOL_OUTPUT, [_finding("prompt_injection")])
    assert d.action == Action.ALLOW and not d.findings
    d = policy.decide(Stage.TOOL_OUTPUT, [_finding("prompt_injection"), _finding("exfiltration")])
    assert d.action == Action.REDACT and [f.check for f in d.findings] == ["exfiltration"]
    assert Policy().decide(Stage.TOOL_OUTPUT, [_finding("prompt_injection")]).action == Action.REDACT
