# Evaluate an AI app

Open [Apps](http://127.0.0.1:8000/dashboard#apps), enter a test API endpoint and describe its users, rules, exceptions and desired behavior. Aetheris writes acceptance criteria, creates synthetic cases, runs the app, checks its replies and explains what to improve. The description is the source of truth. Include facts such as your return window if they matter.

**Use an authorized test instance with side effects disabled.** The server sends actual POST requests. Keep live accounts, real personal data, tools that can change external records and production service credentials out of this workflow. No external messages, purchases or deployments should be possible from the test environment.

## Connections

The default request is a single JSON object such as `{"message":"When are you open?"}`. The response should contain a text field such as `{"answer":"Weekdays from nine to five."}`. Use **Authentication & request format** to configure other common APIs.

| Setting | Behavior |
|---|---|
| Endpoint | Hosted HTTPS on port 443. For local testing, HTTP on literal localhost or 127.0.0.1 with a port over 1023 other than 8000. Supply the full API path. |
| App credential | Optional dedicated Bearer token or X-API-Key value. Use a restricted credential. Only the test app receives this header. |
| Input | One top-level field named message, input, prompt or a custom field. OpenAI chat mode sends a single user message in `messages` with streaming disabled. Set the model ID when required. |
| Reply | Automatic detection includes answer, reply, response, output, text, message, content and OpenAI choices. Set a dotted path such as `data.items.0.text` for another response shape. |
| Limits | Uncompressed JSON up to 128 KiB, 12,000 characters per answer and an 88-second overall deadline. No redirects. No query credentials, browser sessions, streaming or tool execution. |

Use **Test input instructions** to constrain generated questions, for example by language or length. Only the generator receives these instructions. The judge sees your product description, each input and its replies. Generated expectations are suggestions. Aetheris checks supporting quotes against the replies. With multiple configured providers, a proposed failure goes to a different provider without the original verdict. If that check is unavailable or the reviewers disagree, the case needs review.

Use **Edit requirements and rerun** to correct an ambiguous description. Aetheris keeps the saved inputs and archived reports, drops expectations based on the old description and resets regression comparisons. This starts a new run with real app requests.

Use a small adapter if your app needs a different protocol. A browser page or repository URL alone cannot answer synthetic inputs. Each test is a standalone request. Aetheris sends `X-Aetheris-Test: synthetic` and a distinct `Idempotency-Key` for each logical call. Honor the latter on the app side because a worker interruption can replay an in-flight request.

## Running and monitoring

1. Select **6**, **24**, **60**, **120** or **200** cases. Aetheris repeats one case per ten, rounded up, to check for contradictory replies. A 24-case run ordinarily makes 27 app requests, plus separate calls for AI planning, generation, assessment and summary. Retries and provider fallback can consume additional quota. Start small.
2. The dashboard defaults to daily monitoring. **Once** disables automatic repeats. Hourly, daily or weekly runs start when due after the last run finishes. A running API worker and working credentials are required. You can close the browser. An overdue run resumes when the server returns. Missed intervals do not accumulate.
3. **Start evaluation** begins immediately. Watch progress, inspect the generated expectations and check **Provider activity** for failures or fallback. The app URL and key stay fixed for each connection. AI tasks use your configured [providers](WORKSPACE.md). The description, generated examples, replies and assessment text may reach the enabled providers. Credential detection is best effort.
4. Review the actual and repeated answers, expected behavior, reasoning, suggested changes and previous answer. The model can misunderstand a requirement. Review evidence before making release decisions. A pass means the judge found support on that case. Uncertain judgments and transport errors remain separate. An incomplete run cannot establish a passing result.
5. **Run again** reuses the suite. The latest conclusive pass or fail per case on a completed run is the comparison point. A new failure after a pass is a regression. A pass after a failure is a resolution. For a different description or a fresh suite, create a new connection.
6. **Run history** keeps 30 completed summaries and ten detailed reports. Export JSON before removing a connection. Removing it deletes its active job, credential and reports from the application database. Backups follow the operator's retention policy. Stop & pause cancels future steps. Requests already in flight can finish.

Repeated connection errors, invalid credentials, rate limits and possible credential echoes can interrupt a run early. Check the error and provider activity before retrying. Manage connection lets you replace the app credential. Each workspace holds up to ten connected apps.

## Integration after an update

An update pipeline can trigger the same suite immediately with the authenticated app ID shown under **Manage connection**. Send the workspace bearer token via your secret manager. Keep it separate from the test endpoint key.

| Request | Purpose |
|---|---|
| `GET /v2/studio/apps` | List the caller's apps and latest results |
| `POST /v2/studio/apps/{id}` with `{"command":"run"}` | Start a rerun. An active run returns 409. |
| `GET /v2/studio/apps/{id}` | Read phase, counts, evidence, activity, history and the next schedule |
| `GET /v2/studio/apps/{id}/reports/{number}` | Read one retained report |
| `POST /v2/studio/apps/{id}` with `{"command":"schedule","interval":24}` | Schedule a repeat in hours. Supported values are 0, 1, 24 and 168. |
| `POST /v2/studio/apps/{id}` with `{"command":"stop"}` | Cancel queued work and disable the schedule |

Poll for `completed`, `failed` or `stopped`. Inspect the individual outcome counts. A completed run can contain failures. This workflow does not modify immutable release evidence.

## Operations

Follow [Kubernetes and PostgreSQL](KUBERNETES.md) for schema 004. Configure a stable `AETHERIS_VAULT_KEY` on all replicas, a service-scoped `read` plus `agent` identity per user and exact approved endpoints for production. Set `AETHERIS_APP_ENDPOINTS` in the existing `aetheris-providers` Secret using a JSON mapping by tenant and service.

```json
{"example-tenant":{"support":["https://staging.example.org/api/chat"]}}
```

Production rejects unlisted endpoints. Use an egress policy that restricts each environment to the intended app and AI providers. The worker checks configured identities and destinations at each step, validates DNS answers, and connects to the selected public address while preserving the TLS hostname. Keep application request bodies, responses and authorization headers out of access logs.

The server encrypts connection settings, credentials and evidence with the workspace vault. Each worker claims one bounded step in SQL and releases its connection during network calls. Worker recovery uses a 100-second lease and a revision check. Set `AETHERIS_EVALUATOR=off` only on API replicas that must not process jobs. Keep at least one enabled worker. Enforce resource and provider budgets in addition to API rate limits. Monitor `aetheris_app_runs_total`, [alert rules](../infra/otel/alerts.yml) and worker logs. Configure your own alert routing. No third-party notification destination is enabled by default.
