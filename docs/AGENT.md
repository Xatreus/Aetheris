# Investigations and edge-case evaluations

## Local setup

Use Python 3.11+ and uv from the repository root. Keep the dashboard on loopback. Create a new `.env` only if none exists.

```powershell
uv sync --project apps/control-plane --locked --extra dev --extra ml
if (!(Test-Path .env)) { Copy-Item .env.example .env }
```

Enter credentials in the ignored `.env` file using an editor. Avoid shell history. Environment variables already present in the process take precedence. The order follows [NexPilot b3c1be6](https://github.com/Xatreus/NexPilot/blob/b3c1be6/app/providers.py). Availability, free allowances, data retention and model access depend on each account. Check them before sending traffic. Each model ID has a corresponding `*_MODEL` override.

| Priority | Provider | Secret | Default model |
|---|---|---|---|
| 1 | Groq | GROQ_API_KEY | openai/gpt-oss-120b |
| 2 | Gemini | GEMINI_API_KEY | gemini-flash-lite-latest |
| 3 | Z.ai | ZAI_API_KEY | glm-4.5-flash |
| 4 | NVIDIA | NVIDIA_API_KEY | poolside/laguna-xs-2.1 |
| 5 | Cloudflare | CLOUDFLARE_API_KEY plus CLOUDFLARE_ACCOUNT_ID (32 hex digits) | @cf/openai/gpt-oss-120b |

The following PowerShell commands use the project environment. On Linux replace `.venv/Scripts/python.exe` with `.venv/bin/python`.

```powershell
$py = "./apps/control-plane/.venv/Scripts/python.exe"
& $py scripts/local.py check
& $py scripts/live_check.py
& $py scripts/local.py lab
```

1. **Check** sends a fixed JSON task to each configured provider. It exits 2 for any missing or failed entry. No real evidence is used.
2. **Live check** uses a temporary SQLite database. A synthetic 99% result fails one critical case. Each provider takes one turn on the same conversation in isolation. It checks the decision identity, cited answer, provider, conversation ID, signal continuity and deletion. Expect up to 15 requests with all five enabled. This checks interoperability. The automated mock tests separately inject mid-request failures and compare full retry messages. Neither test proves a model's reasoning is correct.
3. **Lab** trains local classifiers. Open [Investigation](http://127.0.0.1:8000/releases#incident) and ask which check failed. Review the provider activity table, then continue or clear context. Use `scripts/local.py serve` instead for the [prompt tester](WORKSPACE.md) and your own releases.

All three commands can use provider quota once keys are supplied. The lab sends investigation data only when an investigation is requested. Keep live checks outside CI.

## Routing and privacy

Set `AI_FALLBACK_ORDER` to an ordered comma-separated subset or `off`. Unknown IDs fail startup. Missing credentials are skipped. To share server keys the operator must set `AETHERIS_AI_TENANT` to the authorized tenant. Its local value is `local`. Shared installations require a separate `["read","agent"]` identity for hosted investigations. Keep the environment isolated by tenant. The dashboard exposes enabled provider names, never their keys. The CLI probe and pinned replay are direct runner operations that use the operator’s own environment.

For every hosted release investigation the agent chooses up to two evidence sources, finishes the remaining read-only checks and asks for a hypothesis citing observed tools. A failed provider leaves the route for that investigation. Retries reuse the same question, prior history, evidence and permitted tools. Successful providers stay active through synthesis. The next investigation starts from configured priority. Pick a preferred provider in the dashboard or send `preferred_provider` to try one enabled destination first. The remaining authorized backups keep their relative order. Each process limits concurrent calls to six, with a 75-second routing budget and 20-second attempt cap. Access denials, rate limits and upstream failures apply process-local cooldowns. Configure ingress quotas and provider-side spending caps across replicas.

A model cannot submit SQL, change policies or deploy. Provider responses are unverified. When all hosted calls fail the rules report still works. When no hosted route is enabled the local Ollama path remains available. Hosted questions require an enabled route. HTTPS destinations are fixed. Provider response bodies and secrets are excluded from the audit trail. Attempts record provider, step, status and reported usage. Monitor `aetheris_provider_calls_total` and `aetheris_provider_tokens_total`.

Hosted providers can receive numeric policy and evidence summaries, categorical flags, optional questions and the last four remembered hosted exchanges. Case identifiers, service labels, raw predictions, request traces and deployment credentials are excluded from generated evidence. Input filters cannot reliably identify confidential text. Only submit approved questions. Disable destinations that cannot receive this information.

Use `POST /v2/decisions/{id}/investigate` with `{"remember":true,"question":"Which check changed?"}`. Include the returned `conversation_id` on follow-ups. The server checks tenant, actor, service, decision ID and digest. Concurrent writes with a stale revision return 409. A forgotten or expired ID returns 404. Sessions expire after 30 minutes idle. The database stores bounded context in plaintext, so use encrypted storage and approved backup retention. Schedule `aetheris purge-contexts` for physical cleanup. Clearing context cannot remove provider-side copies or prior backups.

## Evaluate your own release

The [30-case JSONL example](../examples/edge-cases.jsonl) covers numeric boundaries, Unicode, formatting, structured output, ambiguous facts, abstention, redaction and instruction handling. Replace it with representative data. Every line needs an opaque unique ID, a prompt and an assertion. A JSONL file contains data only. The API never runs submitted code.

```json
{"id":"missing-city","prompt":"The source lists no city. Answer UNKNOWN when absent.","exact":"UNKNOWN","critical":true}
```

Run `scripts/local.py serve` first. In another PowerShell terminal use the commands below. These two replays send 60 prompts to the chosen provider and consume quota. Review the dataset before running. Use a new output directory for another attempt.

```powershell
$cli = "./apps/control-plane/.venv/Scripts/aetheris.exe"
New-Item -ItemType Directory reports/edge
uv run --project apps/control-plane --frozen --no-sync --env-file .env aetheris replay examples/edge-cases.jsonl --provider groq --service answers --version v1 --system examples/concise.txt --output reports/edge/v1.json
uv run --project apps/control-plane --frozen --no-sync --env-file .env aetheris replay examples/edge-cases.jsonl --provider groq --service answers --version v2 --system examples/strict.txt --output reports/edge/v2.json
$a = (& $cli upload reports/edge/v1.json | ConvertFrom-Json).run_id
$b = (& $cli upload reports/edge/v2.json | ConvertFrom-Json).run_id
& $cli gate answers $a $b --output reports/edge/decision.json
```

A replay pins the chosen provider, model name and system text. Changing providers automatically during evaluation would mix releases. Model aliases can change upstream. Use a versioned deployment and the SDK with your own build digest for stronger provenance. The output files contain IDs and measurements. Keep prompts and answers on the runner or selected service. Supply both `--input-price` and `--output-price` in USD per million tokens to estimate costs from reported usage. Missing usage remains unknown.

- `exact`, `contains`, `excludes` and `max_chars` use literal text. `json_equals` ignores object order and rejects duplicate keys and nonfinite numbers. `number` uses absolute `tolerance`. `max_ms` scores late responses as timeouts. Use one or more assertions per row.
- `critical` requires full credit for that case. Add `required_cases` in a service policy to prevent a producer accidentally omitting mandatory cases. Missing required cases or missing measurements for an enabled budget yield an inconclusive result. `max_total_tokens`, `max_cost_usd`, `max_latency_ms` and `max_regressions` are optional candidate limits. Existing sample and cohort requirements still apply. Take care when republishing a policy because omitted fields reset to defaults.
- Use `sightline.replay.replay` with trusted Python callbacks for domain-specific tests. The predictor takes a Case and returns an Answer. Optional `score(case, answer)` runs after literal assertions and must return a finite score from zero to one. Version the scorer and its reference data. Expected transport failures count as failure observations. An unexpected SDK or scoring error aborts the run. The packaged `sightline.adapters` helpers accept caller-managed OpenAI, Anthropic, Ollama or Hugging Face Transformers clients. Pin and install the chosen SDK separately.
- A reference match can detect a known unsupported answer. General factuality and relevance require a curated reference, a domain scorer or human review. Calibrate the thresholds and repeat measurements under representative load before enforcing them.

```python
from sightline import cli
from sightline.replay import Answer, replay

def evaluate_cases(api, cases, build_digest, version, predict_text, grade):
    run = replay(cases, lambda case: Answer(text=predict_text(case.prompt)),
                 service="answers", environment="staging", version=version,
                 artifact_sha256=build_digest, evaluator="rubric-v2", score=grade)
    return cli.upload(api, run["manifest"], run["results"])
```
