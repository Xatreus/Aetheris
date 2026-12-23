# Test your own AI

Start the server as described in the [README](../README.md). Open [the tester](http://127.0.0.1:8000/dashboard#tester). You can begin without a dataset, an API key or a release.

1. Paste the user input and a response in **Paste answers**. Add a second answer for comparison. **Check answers** runs in your browser. For a live test, choose **Live models**, select a connected model and enter any instructions and inputs. **Compare models** also lets you change only the instructions. Each input goes to each selected model once. The expected answer stays out of the generation request.
2. Choose a case-sensitive check or review answers yourself. Exact comparison includes whitespace. JSON comparison ignores object key order and respects array order. It uses JavaScript JSON parsing, including its number precision and handling of duplicate keys. For exact identifiers use strings. Failed requests are counted separately. Retry a failed answer without rerunning the others.
3. **Review with AI** sends one input, instructions, answer and your criteria to the selected reviewer. Use a different model when possible and verify the advice yourself. It never changes a rating. **Discuss results** prepares a question with the current test attached. Edit the question and press Enter or Send. Shift+Enter starts a new line. Use an answer as new instructions or another test case.
4. Choose **Save test** to store a private snapshot or **Export** to download the results as JSON. Saved tests shows the latest 50 snapshots. Opening one loads an editable copy. Saving it creates a new snapshot. Delete unwanted snapshots in Saved tests. Backups may retain older copies. Unsaved work and chat are lost on navigation or reload.

The [Releases](http://127.0.0.1:8000/releases) page is for teams using [paired evaluation](REPLAY.md) and recorded release evidence. Prompt tests and advisory chat have no authority to approve deployments. The optional classifier lab has its own database.

## Import up to 50 cases

Use a UTF-8 JSONL file up to 1 MB. Put one object on each line. For example, a support team can check whether a bot asks for clarification when two dates are possible.

```json
{"prompt":"Reschedule it for 03/04.","check":"review"}
{"prompt":"What is your return window?","check":"contains","expected":"30 days","answers":["You have 30 days.","Returns are final."]}
```

A prompt is required. Checks are `review`, `exact`, `contains`, `excludes`, `json` and `json_equal`. Use a string for `expected`, including for serialized JSON. Supplying one or two strings in `answers` selects paste mode. Import replaces current inputs. Save your results first.

## Keys, privacy and limits

- A local server on loopback has a single shared identity. Run it only on a trusted single-user machine. Use the providers button to add a personal key, model ID and Cloudflare account ID where needed. Verification uses a short live request. An unsuccessful verification leaves an existing connection intact. The server returns status and model names. Only the theme preference is kept in browser storage.
- Keys and saved tests are encrypted in the database with Fernet. Local mode creates `apps/control-plane/.aetheris-private/key` on first save when using the launcher. Protect that file with OS permissions and keep its backup separate. Production requires `AETHERIS_VAULT_KEY` from a secret manager. A missing or incorrect key can prevent access to existing data. Follow the [PostgreSQL procedure](KUBERNETES.md). The running service can decrypt stored data. Use TLS, a trusted server and separate identities for each user.
- Scope is tenant, actor and service. Personal keys override server credentials for that provider. Removing a personal key restores any available server credential. The administrator controls destinations with `AI_FALLBACK_ORDER`. Operator keys from `.env` apply only to the authorized tenant. A read-only identity can check pasted answers. Use `read` and `agent` for live requests, personal keys and storage.
- Ask Aetheris shares your question, up to six recent exchanges and any selected attachment with the displayed providers. The browser keeps chat in tab memory. Each fallback receives the same messages. Disable automatic fallback to restrict a turn to one provider. Clear the conversation before changing data boundaries. Attachments are limited to 24,000 characters and saved snapshots to 512,000 UTF-8 bytes. Leave out personal data and secrets. Filtering is best effort.
- Live tests and individual reviews stay on the chosen provider. They can consume quota even if stopped. Six concurrent upstream requests per worker are allowed. Server credentials, retries, free allowances and rate limits are described in [the agent guide](AGENT.md). Model availability varies by account.
