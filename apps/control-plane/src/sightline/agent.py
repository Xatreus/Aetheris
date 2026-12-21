"""Read-only incident investigation. Planning has no access to arbitrary tools, URLs or text."""

import json
import os
import re

import httpx
import sqlalchemy as sa
from fastapi import APIRouter, HTTPException, Request

from . import comparison, db, live
from . import schema_v1 as t
from .investigation_memory import Forget, Options, scope
from .schemas import Label

router = APIRouter(prefix="/v2/decisions")

ACTIONS = {
    "groups": "Review newly incorrect examples in the worst affected cohort and check its labels.",
    "quality": "Reproduce lost cases with the same preprocessing, artifact and evaluator.",
    "runtime": "Check request traces and dependency timings for the measured release.",
    "shift": "Check feature preparation and compare label frequencies with the frozen reference.",
    "simulation": "Validate the stress result on a fresh labeled sample before attributing a live incident.",
    "missing": "Collect a fresh window from the correct release and verify telemetry delivery.",
    "incomplete": "Rebuild a complete matched replay before making a release decision.",
    "steady": "Continue monitoring the canary and retain the decision as a reference.",
}


def ask(model, schema, prompt, signals, budget=48):
    payload = {
        "model": model,
        "stream": False,
        "format": schema,
        "options": {"temperature": 0, "num_predict": budget},
        "messages": [
            {"role": "system", "content": prompt},
            {"role": "user", "content": json.dumps(signals)},
        ],
    }
    with httpx.Client(timeout=12, trust_env=False, follow_redirects=False) as client:
        response = client.post("http://127.0.0.1:11434/api/chat", json=payload)
        data = response.raise_for_status().json()
    return json.loads(data["message"]["content"])


def plan(model, remaining, observed):
    schema = {
        "type": "object",
        "properties": {"next": {"type": "string", "enum": remaining}},
        "required": ["next"],
        "additionalProperties": False,
    }
    parsed = ask(
        model,
        schema,
        "Choose the next release evidence source to investigate. Previous signals are historical "
        "context only. Always check current evidence. Return only JSON.",
        {"signals": observed, "available": remaining},
    )
    if not isinstance(parsed, dict) or set(parsed) != {"next"} or parsed["next"] not in remaining:
        raise ValueError("Unrecognized tool")
    return parsed["next"]


def hypothesis(model, signals, tools):
    schema = {
        "type": "object",
        "properties": {
            "hypothesis": {"type": "string", "minLength": 1, "maxLength": 400},
            "evidence": {
                "type": "array",
                "items": {"type": "string", "enum": tools},
                "minItems": 1,
                "maxItems": 4,
            },
        },
        "required": ["hypothesis", "evidence"],
        "additionalProperties": False,
    }
    item = ask(
        model,
        schema,
        "Suggest one tentative explanation for the release evidence, in plain language. "
        "Cite the relevant tools. Controlled shifts are experiments. Never claim a live incident "
        "without live evidence. Use previous signals only for comparison. Base the hypothesis on "
        "current evidence. Do not give commands or change the verdict. Return only JSON.",
        {"signals": signals, "tools": tools},
        192,
    )
    if not isinstance(item, dict) or set(item) != {"hypothesis", "evidence"}:
        raise ValueError("Unexpected response")
    note, refs = item["hypothesis"], item["evidence"]
    if (
        not isinstance(note, str)
        or not 1 <= len(note.strip()) <= 400
        or not note.isprintable()
        or "://" in note
        or not isinstance(refs, list)
        or not 1 <= len(refs) <= 4
        or not all(name in tools for name in refs)
    ):
        raise ValueError("Invalid hypothesis")
    return item


def history(engine, user, record):
    service = record["request"]["service"]
    d = t.decisions.c
    with engine.connect() as conn:
        prior = conn.execute(
            sa.select(d.id, d.verdict)
            .where(
                db.scoped(t.decisions, user, service),
                d.created <= record["created"],
                d.id != record["id"],
            )
            .order_by(d.created.desc(), d.id)
            .limit(10)
        ).all()
    return {
        "count": len(prior),
        "blocked": sum(r.verdict == "block" for r in prior),
        "decision_ids": [r.id for r in prior],
    }


def health(user, record, production):
    windows = record["windows"]
    try:
        backend = live.metrics_backend(user, production)
    except HTTPException:
        backend = None
    if backend and record.get("candidate") and record["decision"] != "inconclusive":
        try:
            end = db.now()
            with httpx.Client(base_url=backend, timeout=2, trust_env=False) as client:
                return {**live.measure(client, record, end), "end": end, "source": "prometheus"}
        except (httpx.HTTPError, KeyError, TypeError, ValueError, IndexError):
            return {"status": "inconclusive", "reason": "telemetry_unavailable"}
    if windows:
        return {**windows[0], "source": "stored_window"}
    return {"status": "unavailable"}


def investigate(record, user, engine, production, previous=None):
    analysis = record.get("quality_analysis") or {}
    failures = record["reasons"]
    signals = {
        "verdict": record["decision"],
        "quality_loss": bool(set(failures) & {"quality", "quality_drop", "relative_quality"}),
        "cohort_loss": "cohort_quality" in failures,
        "latency": any(r.startswith("p95") for r in failures),
        "errors": "error_rate" in failures,
        "has_drift": bool(record["drift"]),
    }

    # Never nest a previous investigation inside a new snapshot. Keep the prior
    # aggregates separate while the planner acquires current evidence.
    def observed():
        return {**signals, "previous": previous} if previous is not None else signals.copy()

    findings = []
    if overall := analysis.get("overall"):
        signals.update(quality_delta=overall["delta"], samples=overall["n"])
        findings.append(
            f"Quality changed from {overall['baseline']:.2%} to {overall['candidate']:.2%} across {overall['n']} matched cases."
        )
        if "lost" in overall:
            findings.append(
                f"The candidate lost {overall['lost']} previously correct cases and recovered {overall['gained']}."
            )
    if failures:
        findings.append(
            "Checks requiring review include "
            + ", ".join(r.replace("_", " ") for r in failures)
            + "."
        )
    # Prioritize investigations even when the optional local model is unavailable.
    remaining = ["history", "canary"]
    if analysis.get("cohorts"):
        remaining.insert(0, "cohorts")
    if record["drift"]:
        remaining.insert(0, "drift")
    if signals["errors"] or signals["latency"]:
        remaining.remove("canary")
        remaining.insert(0, "canary")
    model = os.getenv("AETHERIS_OLLAMA_MODEL", "")
    enabled = bool(re.fullmatch(r"[A-Za-z0-9_.:-]{1,80}", model)) and "cloud" not in model.lower()
    fallback = bool(model and not enabled)
    trace = [
        {
            "tool": "release",
            "source": record["id"],
            "data": {"decision": record["decision"], "reasons": failures},
        }
    ]
    advice = []
    if record["decision"] == "inconclusive":
        advice.append("incomplete")
    elif signals["quality_loss"]:
        advice.append("quality")
    if signals["errors"] or signals["latency"]:
        advice.append("runtime")
    steps = 0
    while remaining:
        name = remaining[0]
        planner = "rules"
        if enabled and len(remaining) > 1 and steps < 2:
            try:
                name = plan(model, list(remaining), observed())
                steps += 1
                planner = "ollama"
            except (httpx.HTTPError, ValueError, TypeError, KeyError, IndexError):
                fallback = True
                enabled = False
        remaining.remove(name)
        if name == "history":
            data = history(engine, user, record)
            signals["previous_blocks"] = data["blocked"]
        elif name == "cohorts":
            worst = min(analysis["cohorts"], key=lambda row: row["delta"])
            data = {"worst": worst, "affected": sum(r["regressed"] for r in analysis["cohorts"])}
            if worst["regressed"] and worst["sufficient"]:
                advice.insert(0, "groups")
            signals.update(affected_groups=data["affected"], lowest_cohort_delta=worst["delta"])
            findings.append(
                f"{worst['cohort']} had the lowest change at {100 * worst['delta']:+.2f} percentage points across {worst['n']} cases."
            )
        elif name == "drift":
            data = {
                k: v for k, v in record["drift"][0].items() if k not in ("reference", "current")
            }
            signals["drift_review"] = data["status"] == "review"
            signals.update(
                drift_source=data["origin"],
                input_js=data["input_js"],
                prediction_js=data["prediction_js"],
            )
            source = (
                "Controlled shift experiment"
                if data["origin"] == "controlled_shift"
                else "Observed batch"
            )
            findings.append(
                f"{source} measured input divergence of {data['input_js']:.3f} bits and prediction divergence of {data['prediction_js']:.3f} bits."
            )
            if signals["drift_review"]:
                advice.append("simulation" if data["origin"] == "controlled_shift" else "shift")
            elif data["status"] == "inconclusive":
                advice.append("missing")
        else:
            data = health(user, record, production)
            signals.update(
                runtime_status=data["status"], runtime_source=data.get("source", "unavailable")
            )
            if data.get("source") == "prometheus":
                findings.append("Latest canary status is " + data["status"].replace("_", " ") + ".")
            else:
                findings.append("No fresh canary measurement was available.")
            if (
                data["status"] in ("inconclusive", "unavailable")
                or data.get("source") == "stored_window"
            ):
                advice.append("missing")
            elif data["status"] == "review":
                advice.append("runtime")
        trace.append({"tool": name, "planner": planner, "source": record["id"], "data": data})
    note = None
    if enabled:
        try:
            note = hypothesis(model, observed(), [step["tool"] for step in trace])
        except (httpx.HTTPError, ValueError, TypeError, KeyError, IndexError):
            fallback = True
    report = {
        "findings": findings,
        "model_note": note,
        "decision_id": record["id"],
        "decision_sha256": record["sha256"],
        "verdict": record["decision"],
        "planner": "ollama" if steps else "rules",
        "fallback": fallback,
        "observations": trace,
        "recommendations": [ACTIONS[key] for key in dict.fromkeys(advice or ["steady"])],
        "human_review_required": True,
    }
    if previous is not None:
        # Rules still provide a comparison when planning or hypothesis generation fails.
        report["changed_signals"] = sorted(
            k for k in signals.keys() | previous.keys() if signals.get(k) != previous.get(k)
        )
    return report, signals


@router.post("/{key}/investigate")
def investigation(request: Request, key: Label, options: Options | None = None):
    user = request.state.user.require("read")
    record = comparison.detail(request, key)
    options = options or Options()
    state = request.app.state
    owner = scope(user, record)
    previous = state.investigations.read(owner, options.conversation_id)
    report, signals = investigate(record, user, state.engine, state.access.production, previous)
    if options.remember or options.conversation_id:
        report["conversation_id"] = state.investigations.save(
            owner, options.conversation_id, previous, signals
        )
    return report


@router.post("/{key}/investigate/forget")
def forget(request: Request, key: Label, payload: Forget):
    user = request.state.user.require("read")
    owner = scope(user, comparison.detail(request, key))
    request.app.state.investigations.forget(owner, payload.conversation_id)
    return {"forgotten": True}
