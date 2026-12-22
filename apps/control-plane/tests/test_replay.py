import json

import pytest
from fastapi.testclient import TestClient

from sightline import cli, db
from sightline.main import app
from sightline.replay import Answer, Case, failure, read_cases, replay


@pytest.mark.parametrize(
    "checks,text,reason",
    [
        ({"exact": ""}, "", None),
        ({"exact": "é"}, "e\u0301", "mismatch"),
        ({"contains": ["abc"]}, "ab", "missing"),
        ({"excludes": ["private"]}, "private", "forbidden"),
        ({"json_equals": {"a": 1}}, '{"a":true}', "mismatch"),
        ({"json_equals": None}, "null", None),
        ({"json_equals": {}}, '{"a":1,"a":2}', "format"),
        ({"json_equals": {}}, '{"a":1e999}', "format"),
        ({"number": 42, "tolerance": 0.1}, "42.09", None),
        ({"number": 42}, "NaN", "numeric"),
        ({"number": 42}, "-Infinity", "numeric"),
        ({"max_chars": 1}, "🙂", None),
    ],
)
def test_assertions(checks, text, reason):
    assert failure(Case(id="a", prompt="", **checks), text) == reason


def batch(version, predict, **opts):
    cases = [Case(id="case-" + str(i), prompt="private input", exact="ok") for i in range(100)]
    return replay(
        cases,
        predict,
        service="guard",
        version=version,
        environment="stage",
        artifact_sha256=db.digest(version),
        **opts,
    )


def test_policy_and_missing_metrics():
    def predict(c):
        if c.id == "case-1":
            raise TimeoutError
        return Answer(text="ok", tokens=1, cost_usd=0.01)

    def success(c):
        return Answer(text="ok", tokens=1, cost_usd=0.01)

    with TestClient(app) as api:
        refs = []
        for release, func in [("a", success), ("b", predict), ("c", success)]:
            data = batch(release, func)
            assert "private input" not in json.dumps(data)
            for row in data["results"]:
                row["latency_ms"] = 10
            refs.append(cli.upload(api, data["manifest"], data["results"])["run_id"])

        def gate(limits, index=1):
            api.post("/v2/policies/guard", json=limits).raise_for_status()
            return cli.evaluate(api, "guard", refs[0], refs[index])

        try:
            assert gate({})["decision"] == "pass"
            assert gate({"required_cases": ["case-1"]})["reasons"] == ["critical_cases"]
            assert gate({"required_cases": ["absent"]})["decision"] == "inconclusive"
            assert gate({"max_total_tokens": 500})["reasons"] == ["missing_tokens"]
            assert gate({"max_regressions": 0})["reasons"] == ["regression_count"]
            assert gate({"max_latency_ms": 9}, 2)["reasons"] == ["max_latency"]
            assert gate({"max_total_tokens": 99, "max_cost_usd": 0.99}, 2)["reasons"] == [
                "tokens",
                "cost",
            ]
            assert gate({"max_total_tokens": 100, "max_cost_usd": 1}, 2)["decision"] == "pass"
        finally:
            api.post("/v2/policies/guard", json={}).raise_for_status()


def test_custom_score():
    data = batch("v1", lambda _: Answer(text="ok"), score=lambda c, a: 0.7, evaluator="partial-v1")
    assert data["results"][0]["quality"] == 0.7
    with pytest.raises(ValueError):
        batch("v2", lambda _: Answer(text="ok"), score=lambda c, a: float("nan"), evaluator="x")


def test_pinned_replay(monkeypatch, tmp_path):
    from sightline import providers

    monkeypatch.setenv("GROQ_API_KEY", "only-for-tests")

    async def call(spec, messages, timeout):
        assert spec.name == "groq" and messages[1]["content"] == "word"
        return "ok", {"prompt_tokens": 10, "completion_tokens": 5}

    monkeypatch.setattr(providers, "complete", call)
    source = tmp_path / "cases.jsonl"
    template = tmp_path / "prompt"
    target = tmp_path / "results.json"
    source.write_text('{"id":"x","prompt":"word","critical":true,"exact":"ok"}')
    template.write_text("Repeat")
    args = [
        "replay",
        str(source),
        "--provider",
        "groq",
        "--system",
        str(template),
        "--output",
        str(target),
        "--service",
        "demo",
        "--version",
        "v1",
        "--input-price",
        "1",
        "--output-price",
        "2",
    ]
    assert cli.main(args) == 0
    data = json.loads(target.read_text())
    assert data["manifest"]["critical_cases"] == ["x"]
    assert data["results"][0]["cost_usd"] == 0.00002
    assert cli.main(args) == 2
    source.write_text('{"id":"x","prompt":"a","prompt":"b"}')
    with pytest.raises(ValueError):
        read_cases(source)


def test_client_adapters():
    from types import SimpleNamespace as Object

    from sightline import adapters

    case = Case(id="x", prompt="hello")
    reply = Object(content="ok")
    client = Object(
        chat=Object(
            completions=Object(
                create=lambda **kw: Object(
                    choices=[Object(finish_reason="stop", message=reply)],
                    usage=Object(total_tokens=7),
                )
            )
        )
    )
    assert adapters.openai(client, "pinned", "task")(case) == Answer(text="ok", tokens=7)
    client = Object(
        messages=Object(
            create=lambda **kw: Object(
                stop_reason="end_turn",
                content=[Object(type="text", text="ok")],
                usage=Object(input_tokens=4, output_tokens=2),
            )
        )
    )
    assert adapters.anthropic(client, "pinned", "task")(case).tokens == 6
    client = Object(
        chat=lambda **kw: Object(
            message=reply, done=True, done_reason="stop", prompt_eval_count=1, eval_count=2
        )
    )
    assert adapters.ollama(client, "pinned", "task")(case).tokens == 3
    assert (
        adapters.transformers(lambda prompt, **kw: [{"generated_text": prompt}])(case).text
        == "hello"
    )
