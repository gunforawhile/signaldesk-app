# SignalDesk portfolio walkthrough

## Two-minute demo

1. Open the dashboard and point out the live connection and 24-hour event chart.
2. Select a grouped issue; show its event history, investigation notes, nearby deployment, and possible deployment timing hint.
3. Run `python examples\run_sample_service.py` after saving a project key in `api/.env`. Explain that the client sends a release marker followed by a fresh error.
4. In the API docs, show the admin endpoint that creates a separate project key. Explain that the response reveals the raw token once while PostgreSQL stores only its SHA-256 digest.
5. Describe the retry path: a sender reuses `client_event_id` after an uncertain response, and the project’s issue count is not incremented twice.
6. Point to the 429 response and `Retry-After` behavior for per-project rate limits.

## Engineering discussion prompts

- Why use a database unique index and transaction lock for idempotency?
- How does project scope constrain issue, event, metric, deployment, and note queries?
- Why use Server-Sent Events for a one-way live dashboard feed?
- How does the dashboard keep API keys out of browser JavaScript?
- Which current limits would you address before a production rollout?

## Resume wording

> Built SignalDesk, a multi-project incident-triage MVP with hashed project API keys, retry-safe event ingestion, PostgreSQL-backed per-project rate limits, live Server-Sent Event updates, 24-hour event analytics, and deployment-aware issue investigation.

Keep the claim at MVP scale. Add measured throughput, latency, or reliability numbers only after running a repeatable workload and recording the results.
