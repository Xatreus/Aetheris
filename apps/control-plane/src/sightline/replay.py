"""Trusted runner SDK. Only metrics and opaque identifiers cross the control-plane boundary."""

import asyncio
import json
import math
from time import perf_counter

import httpx
from pydantic import Field, model_validator

from . import db, providers
from .schemas import Label, Manifest, Observation, Strict
from .security import unique


def strict_json(text):
    def reject(_):
        raise ValueError("Non-finite JSON number")

    def number(value):
        result = float(value)
        return result if math.isfinite(result) else reject(value)

    return json.loads(text, object_pairs_hook=unique, parse_constant=reject, parse_float=number)


class Case(Strict):
    id: Label
    prompt: str = Field(max_length=32768)
    critical: bool = False
    cohort: Label | None = None
    exact: str | None = None
    contains: list[str] = Field(default_factory=list, max_length=64)
    excludes: list[str] = Field(default_factory=list, max_length=64)
    json_equals: object | None = None
    number: float | None = None
    tolerance: float = Field(default=0, ge=0)
    max_chars: int | None = Field(default=None, ge=0)
    max_ms: int | None = Field(default=None, ge=1, le=3600000)

    @model_validator(mode="after")
    def checks(self):
        if any(not x for x in self.contains + self.excludes):
            raise ValueError("Empty assertion")
        if self.tolerance and self.number is None:
            raise ValueError("Tolerance needs a target")
        return self


class Answer(Strict):
    text: str = Field(max_length=128000)
    tokens: int | None = Field(default=None, ge=0, le=1_000_000_000)
    cost_usd: float | None = Field(default=None, ge=0, le=1_000_000)


def failure(case, text):
    if any(x in text for x in case.excludes):
        return "forbidden"
    if any(x not in text for x in case.contains):
        return "missing"
    if case.exact is not None and text != case.exact:
        return "mismatch"
    if case.max_chars is not None and len(text) > case.max_chars:
        return "format"
    if "json_equals" in case.model_fields_set:
        try:
            if db.digest(strict_json(text)) != db.digest(case.json_equals):
                return "mismatch"
        except (ValueError, RecursionError):
            return "format"
    if case.number is not None:
        try:
            number = float(text)
            if not math.isfinite(number) or abs(number - case.number) > case.tolerance:
                return "numeric"
        except (ValueError, OverflowError):
            return "format"
    return None


def read_cases(path):
    cases = []
    with path.open("rb") as source:
        while line := source.readline(131073):
            if len(line) > 131072 or len(cases) >= 10000:
                raise ValueError("Workload exceeds limit")
            cases.append(Case.model_validate(strict_json(line.decode("utf-8"))))
    return cases


def replay(
    cases,
    predict,
    *,
    service,
    environment,
    version,
    artifact_sha256,
    evaluator="assertions-v1",
    score=None,
):
    """predict(case) returns Answer. A custom score(case,answer) returns a number in [0,1]."""
    cases = sorted(cases, key=lambda case: case.id)
    if score and evaluator == "assertions-v1":
        raise ValueError("Version your custom scorer")
    workload = [case.model_dump(exclude_unset=True) for case in cases]
    if not score and any(
        not (
            case.contains
            or case.excludes
            or case.exact is not None
            or "json_equals" in case.model_fields_set
            or case.number is not None
            or case.max_chars is not None
        )
        for case in cases
    ):
        raise ValueError("Each example needs an assertion")
    manifest = Manifest(
        service=service,
        environment=environment,
        version=version,
        artifact_sha256=artifact_sha256,
        workload_sha256=db.digest(workload),
        evaluator=evaluator,
        cases=[case.id for case in cases],
        critical_cases=[c.id for c in cases if c.critical] or None,
    )
    rows = []
    for case in cases:
        start = perf_counter()
        try:
            answer = predict(case.model_copy(deep=True))
        except (TimeoutError, httpx.TimeoutException):
            outcome = "timeout"
        except (providers.Unavailable, httpx.HTTPError, ConnectionError):
            outcome = "error"
        else:
            outcome = "ok"
        elapsed = (perf_counter() - start) * 1000
        usage = {}
        quality = 0
        reason = outcome
        if outcome == "ok":
            if not isinstance(answer, Answer):
                raise TypeError("Expected Answer")
            usage = {"tokens": answer.tokens, "cost_usd": answer.cost_usd}
            if case.max_ms is not None and elapsed > case.max_ms:
                reason = outcome = "timeout"
            else:
                reason = failure(case, answer.text)
                if reason is None:
                    quality = score(case, answer) if score else 1.0
                    if quality != 1:
                        reason = "custom"
        row = Observation(
            case_id=case.id,
            cohort=case.cohort,
            outcome=outcome,
            latency_ms=elapsed,
            quality=quality,
            failure=reason,
            **usage,
        )
        rows.append(row.model_dump(exclude_none=True))
    return {"manifest": manifest.model_dump(exclude_none=True), "results": rows}


def hosted(name, system, input_price=None, output_price=None):
    """One exact model, never fallback. Price arguments are USD per million tokens."""
    spec = providers.configured(name)
    if not spec:
        raise ValueError("Configure the chosen model")
    if (input_price is None) != (output_price is None) or any(
        not math.isfinite(v) or v < 0 for v in (input_price, output_price) if v is not None
    ):
        raise ValueError("Invalid price pair")

    def predict(case):
        messages = [{"role": "system", "content": system}, {"role": "user", "content": case.prompt}]
        if providers.sensitive(system) or providers.sensitive(case.prompt):
            raise ValueError("Potentially sensitive dataset")
        text, usage = asyncio.run(providers.complete(spec, messages, timeout=30))
        count = cost = None
        if len(usage) == 2:
            count = sum(usage.values())
            if input_price is not None:
                cost = (
                    usage["prompt_tokens"] * input_price + usage["completion_tokens"] * output_price
                ) / 1e6
        return Answer(text=text, tokens=count, cost_usd=cost)

    return predict, db.digest(
        {"provider": name, "model": spec.model, "system": system, "adapter": "hosted-v1"}
    )


def run(args):
    if args.output.exists():
        raise ValueError("Choose a new file before running replay")
    predict, artifact = hosted(
        args.provider, args.system.read_text(encoding="utf-8"), args.input_price, args.output_price
    )
    result = replay(
        read_cases(args.dataset),
        predict,
        service=args.service,
        environment=args.environment,
        version=args.version,
        artifact_sha256=artifact,
    )
    with args.output.open("x", encoding="utf-8") as output:
        json.dump(result, output, allow_nan=False)
