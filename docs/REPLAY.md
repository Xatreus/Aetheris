# Release evidence and CI

The [Python runner and JSONL guide](AGENT.md) describes critical cases, pinned model replay, cost and token budgets and custom scorers.

Use a trusted runner to execute the same workload against both builds. The runner owns the model-specific adapter and evaluator. Aetheris receives bounded measurements. It never executes submitted models, contacts arbitrary URLs or loads uploaded code.

## Keyless local example

Start the local API from the [quickstart](../README.md). In PowerShell at the repository root, use an empty output directory.

```powershell
uv run --project apps/control-plane python examples/replay.py reports/demo
$cli = ".\apps\control-plane\.venv\Scripts\aetheris.exe"
$baseline = (& $cli upload reports/demo/baseline.json | ConvertFrom-Json).run_id
$good = (& $cli upload reports/demo/improved.json | ConvertFrom-Json).run_id
$slow = (& $cli upload reports/demo/regression.json | ConvertFrom-Json).run_id
& $cli gate support $baseline $good --output reports/demo/good.json
$LASTEXITCODE
& $cli gate support $baseline $slow --output reports/demo/slow.json
$LASTEXITCODE
```

Expected exits are 0 and 1. On Linux or macOS use `apps/control-plane/.venv/bin/aetheris`. In shared environments configure `AETHERIS_URL` with HTTPS and supply `AETHERIS_TOKEN` from the runner’s secret store. Use separate principals for uploads and release requests. Only the runner needs any model credentials required by its own workload.

## Producer contract

1. `POST /v2/runs` registers `service`, `environment`, immutable release `version`, lowercase `artifact_sha256` and `workload_sha256`, `evaluator` and a unique list of 1–10,000 case IDs in `cases`. Hash the actual build and the canonical workload including dataset, configuration, seed and scoring protocol. Version the evaluator. Use opaque identifiers. Optional `model` and `reference` fields bind registry metadata and aggregate reference counts to this run. Each model can have different metadata.
2. `POST /v2/runs/{id}/results` accepts an object with a `results` array of up to 1,000 rows. Each row contains `case_id`, `latency_ms`, `outcome` (`ok`, `timeout` or `error`) and `quality` from 0 to 1. Failures must score zero. Supply an optional `cohort` on every row of both builds for grouped evaluation. Report wall-clock time including retries. Identical rows are idempotent, conflicting rows return 409 and the whole batch rolls back.
3. `POST /v2/runs/{id}/seal` freezes the manifest and ordered observations. Only the original scoped producer can append or seal. A sealed partial run stays incomplete. Register a fresh run for a new attempt. The CLI accepts JSON containing both `manifest` and `results`. A fresh CLI upload creates a new run.
4. `POST /v2/releases/evaluate` accepts only `service`, `baseline_run_id` and `candidate_run_id`. Require matching environment, case IDs, workload and evaluator, different artifact digests and versions, and both runs sealed and fresh. A digest provides a consistency check. Trust in measurement accuracy comes from the authenticated producer.

The control plane uses nearest-rank p95, failed cases divided by all cases, and mean quality including failures. Default age is 24 hours from registration. At least 30 cases and a positive baseline p95 are required. Candidate limits are p95 ≤ 2,000 ms, p95 increase ≤ 20%, errors ≤ 2% and quality ≥ 0.90. The candidate must also stay within a 2 percentage point absolute drop (`max_quality_drop`) and a 5% relative loss (`max_relative_quality_loss`) from the baseline. A zero baseline has no relative loss check. Each cohort may lose at most 5 percentage points (`max_cohort_drop`). All limits are inclusive.

Use up to 64 cohorts. Keep each case in the same group across runs. A missing `required_cohorts` member, mixed coverage, group mismatch or group below `min_cohort_samples` (default 30) makes the decision inconclusive. With no cohorts and no required list, only overall metrics apply. The [statistics and drift guide](ML_LAB.md) explains the additional evidence.

These are starting values to calibrate on historical releases. A policy principal can append a version with `POST /v2/policies/{service}`. Unspecified fields reset to defaults. Existing decisions retain their policy and digests.

| CLI exit | Meaning | CI action |
|---|---|---|
| 0 | All release checks passed | Eligible for human-approved canary |
| 1 | Measured policy violation | Block promotion and inspect checks |
| 2 | Inconclusive evidence, invalid command or operational error | Hold promotion and restore trustworthy evidence |

Use `GET /v2/decisions/{id}` for frozen evidence and recent annotations. The digest covers the original decision, excluding itself, later windows and exceptions. `POST /v2/decisions/{id}/exceptions` records a policy principal, a short ticket identifier in `reason` and `valid_for_seconds` from 60 to 86,400. An annotation never changes the gate result. `GET /v2/decisions/{id}/incident` separates observed outcomes from missing data and requires human review.
