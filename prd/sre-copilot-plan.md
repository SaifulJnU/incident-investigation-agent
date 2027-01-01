# On-call SRE copilot plan

This file compares the running repository with the target product: an evidence-driven investigation system for on-call engineers. It is a plan. It does not change the product.

Repository name stays `incident-investigation-agent`. The console still says Case file. The positioning name is **AI-powered On-Call SRE Copilot**: an agent that reads logs, metrics, deploys, and code changes, then writes a hypothesis that names its evidence. It does not confirm a root cause, and it does not change production.

The API stays Python and FastAPI. The case record stays the `investigation_runs` row: that row is the 409, the 429, the evidence, and the screen. NATS JetStream is added in front of that row as the durable handoff. A missed `NOTIFY` is gone; a JetStream message stays until the run finishes. A Go rewrite stays out. The package layout can hold the missing features.

## Score

Each row below is done, partial, not started, or declined.

| State | Count | Meaning |
| --- | ---: | --- |
| Done | 38 | The behavior is in this repository and is what a run does today |
| Partial | 0 | A weaker version exists. The spec's version is still to build |
| Not started | 0 | No implementation |
| Declined | 3 | A different design, kept only if a later measurement says the current one failed |

Phase A stores a hypothesis that cites evidence. Phase B stores a UTC timeline and one computed gap. Phase C hands the run to JetStream and resumes finished tool calls. Phase D published one live model score for the twenty cases.

## What is done

| Item | Where it lives |
| --- | --- |
| Case with severity, status, owner, and who opened, mitigated, or resolved it | `incidents`, `status_changes` |
| Up to four related services, each checked against the caller's grant | `incident_services`, incident routes |
| The run row is the job record. `NOTIFY` wakes a worker that is already listening when `NATS_URL` is empty. Claim is fair by owning service. Caps return 429 | `investigation_runs`, `worker.py`, `queue_wake.py` |
| JetStream keeps the handoff until the run is completed or failed. The message id is the run id. A live run is not started twice. A dead worker's run is resumed | `investigation_outbox`, `infrastructure/nats.py`, `services/handoff.py` |
| Each tool call is stored. A resumed run does not repeat a finished call. Connector failures retry with backoff and jitter, then the failure is recorded | `tool_steps`, `services/steps.py`, `services/retry.py` |
| A suggested rollback is an approval row with status `waiting`. Nothing in this product executes it | `approvals`, `services/approval.py` |
| The case sheet lists the steps and can export the hypothesis, the timeline, status history, and tool steps as Markdown. The model transcript stays out | `web/src/IncidentSheet.tsx`, `services/export.py` |
| A second Investigate on the same case returns 409 while one run is queued or running | partial unique index `uq_incident_active_run` |
| When `NATS_URL` is empty, a dead worker's run is failed and the slot is freed. A run past 20 minutes is failed either way | `release_orphaned_runs`, `release_stale_runs` |
| Tools are read-only. The note cannot claim this run restarted, rolled back, or deployed the service | connector modules, `keep_note` |
| Each connector call has a timeout. A run has a tool-call cap (`MAX_CONNECTOR_CALLS`, default 48) | connector clients, `SearchBudget` |
| The model chooses the tool and the query. If it skips a listed source or a named service, the worker sends it back once | `services/agent.py` |
| Evidence is stored apart from the note, with a kind and a source. `observed_at` is the earliest timestamp in that text | `evidence` |
| A leading cause and an alternative are hypothesis rows. Each cites evidence ids. Confidence is a rule on those ids. Status stays `hypothesis` | `hypotheses`, `hypothesis_evidence`, `services/hypothesis.py` |
| A person marks mitigated or resolved. The agent does not | status routes, console |
| Production login is OIDC. Access is the services on the token, plus an admin role | `infrastructure/auth.py` |
| Model plug: Ollama, Amazon Bedrock, OpenRouter for this laptop, and OpenAI when `OPENAI_API_KEY` is set | `infrastructure/llm.py` |
| Connectors exist for CloudWatch, Datadog logs, one Datadog metric, Loki, GitHub commits, one pull request for a commit, one capped commit diff, local files, one HTTP search, and one MCP search | `infrastructure/connectors/` |
| A trace id is read, and a log line that contains one is joined to its span. Local files are used when `TRACE_URL` is empty | `infrastructure/connectors/traces.py`, `examples/traces` |
| The last step of a run returns a report object. A leading cause without an evidence id is rejected. Invalid text is still stored as the note, and an empty note fails the run | `services/report.py` |
| A case has three screens: Overview, Steps, and Evidence. Steps updates while a run is going. Evidence can be filtered, and a step can open the row it stored | `web/src/IncidentSheet.tsx` |
| An investigation is one OpenTelemetry span. Each tool call and each model turn is a child. The span carries the case id, the run id, the owning service, the tool name, and the status. It does not carry the query, the note, or a secret. Spans are exported when `OTEL_EXPORTER_OTLP_ENDPOINT` is set | `core/tracing.py` |
| A finished run stores input and output tokens when the provider reports them. A dollar cost is stored when `MODEL_INPUT_PER_MILLION` and `MODEL_OUTPUT_PER_MILLION` are set. A missing count stays empty, and the cost is not invented | `investigation_runs`, `services/cost.py` |
| A Datadog, Loki, or GitHub call that is rate limited waits once, at most 2 seconds, and tries again. A second limit is stored as a sentence. The response body is not kept | `infrastructure/connectors/http.py` |
| A later tool is refused until the metric, the logs, the commits, and the diff have been called, in that order. A source that is not enabled is skipped. The refusal does not count as a search | `services/agent.py` |
| The checkout sample metric repeats the `latency_ms` values already on the sample log. Last and peak are computed from that file. A service with no file is told there is no local metric. Local compose uses `local_metrics`; Datadog stays optional when keys are set | `examples/metrics`, `connectors/local_metrics.py`, `connectors/datadog.py` |
| Status changes and tool steps are the audit trail. Markdown export includes both. The model transcript is not stored | `status_changes`, `tool_steps`, `services/export.py` |
| A pull request for one commit is read by sha. Local compose reads `examples/changes`. The tool does not open, merge, or change a pull request | `connectors/github.py`, `examples/changes` |
| A company supplies a dependency map with `SERVICE_DEPENDENCIES`. Names are never inferred. The map is a hint; a dependency is searchable only when it is named on the case | `domain/dependencies.py`, compose, `/api/auth/me` |
| The evaluation command can score sample files (`--local`) or one Ollama note per case (`--model`). A timed-out model call is tried once more. On 25 December 2026 a live run printed mean cause 0.20, evidence 1.00, tools 1.00, finish 1.00, with no empty note. The 18 December run stays in its own file. Neither run claims a change in time to repair | `eval/`, `prd/eval-results-2026-12-25.json` |
| Tool timestamps become UTC timeline events. The gap between a commit and the first error after it is computed, and a different gap is dropped from the note | `timeline_events`, `services/timeline.py` |
| React console: sign-in, case list, case sheet, Investigate, evidence, status | `web/src` |
| Local stack, migrations, tests on GitHub Actions, and Prometheus text at `/metrics` | Compose, Alembic, `.github/workflows/tests.yml` |
| Kubernetes events and pod status are read for the case service. Local compose reads `examples/k8s`. The call does not restart, scale, or delete | `connectors/kubernetes.py`, `examples/k8s` |
| PagerDuty can open a case from a mapped incident. A repeated incident id returns the same case. Intake does not start a run and does not call PagerDuty | `api/routes/intake.py`, `services/pagerduty.py` |
| Slack can open a case from a mapped channel. A repeated message id returns the same case. Intake does not start a run and does not post to Slack | `api/routes/intake.py`, `services/slack.py` |

A local run of "Checkout across sources" used both CloudWatch and the sample log file, then read `payments-api`, then followed the `1.42.0` deploy line. CloudWatch had no events. The sample file had the vault timeout. The checkout metric file repeats the two `latency_ms` values on that log. That is a real multi-source investigation. It is not yet the spec's report.

## What is only partial

Nothing is partial. Metrics use Datadog in production and `local_metrics` in local compose. Audit is status changes plus tool steps; the model transcript stays off by design.

## What is not started

Nothing is not started. Kubernetes events are read-only. This repository still does not deploy itself onto a cluster; GitHub Actions already runs the tests.

## What this repository should not add next

| Spec proposal | Decision |
| --- | --- |
| Go API in front of the Python worker | Keep FastAPI. The routes, grants, and run row already exist. A second language splits every case change across two services |
| Redis | Nothing in the hot path needs a cache yet |
| pgvector | The investigation cites tool results. It does not search old incidents by embedding |

Revisit Go only if a company standard requires it. NATS is in the build order below. It does not replace the run row.

## Can the rest land in this structure?

Yes. The packages already split the work:

```text
api/            HTTP, auth, request bodies
domain/         evidence kinds and access rules
repositories/   case and evidence writes
services/       agent loop, queue, note checks
infrastructure/ model plug and connectors
db/ + alembic/  Postgres
web/            React console
tests/          unit and API tests
```

New work has a place without a new service:

| Next feature | Where it goes |
| --- | --- |
| Hypothesis, timeline event, tool step, approval | New tables in `db/models.py` and one Alembic revision. Repositories write them. API schemas return them |
| Diff and trace connectors | A new `Search` on the connector catalog, same pattern as GitHub and Datadog |
| Correlation | A function in `services/` that reads evidence timestamps and writes timeline rows. The model receives those rows. It does not invent the order |
| Checkpoint | The tool-step rows are the checkpoint. A resumed run loads completed steps and does not call those tools again |
| NATS handoff | `infrastructure/nats.py` publishes from an outbox table. The worker pulls a JetStream consumer. Compose adds a `nats` service. Unit tests keep working when NATS is unset |
| Report schema | The agent's last step returns the hypothesis object. Pydantic rejects a missing evidence id. `keep_note` still runs on the text |
| Evaluation | `tests/eval/` with fixtures and a script. It does not run in the request path |
| Screens | Overview, Steps, and Evidence are routes on the case. Overview keeps the note, the hypotheses, and the gap |

`services/gather.py` is the older fixed word search. Investigate no longer uses it. Leave it until the tests that describe connector behavior have a new home. Do not build the new loop on top of it.

## Build order

Each phase is shippable on its own. Do not start a phase by renaming the repository or splitting the API.

### Phase A — Evidence the note can point at

Done. The case sheet shows each hypothesis beside the evidence it cites.

The report stops being only a paragraph.

- Add `hypotheses`: text, confidence `low|medium|high`, status always `hypothesis`, and the evidence ids that support it.
- Add `evidence.observed_at` when the tool result contains a timestamp. Keep `recorded_at` as the write time.
- The agent must attach at least one evidence id to a hypothesis. If it cannot, the hypothesis says the evidence is missing and confidence stays low.
- Alternatives are rows, not a sentence that the next run can forget.
- The case sheet shows the hypothesis under the evidence, with the cited rows beside it.

Done when a reader can open one hypothesis and see the log line and the commit it cites, and the screen does not say "root cause".

### Phase B — Deploys, diffs, and one clock

Done. A local incident can show the sample log, the commit, the diff hunk, and the computed gap.

This is the 02:15 scenario's missing half.

- GitHub tool gains a read of the changed files for one commit, capped in size.
- A timeline builder parses timestamps already returned by logs, metrics, and commits, normalizes them to UTC, and stores ordered events.
- The correlation sentence is computed: "commit abc123 at 02:02, first database timeout at 02:07". The model may quote that sentence. It may not invent a different gap.
- Related services stay a grant list. A company can supply `SERVICE_DEPENDENCIES`. Do not infer a map from service names.
- Local compose grows a `payments-api` sample log so the related-service search returns lines.

Done when one local incident shows the sample log, the commit, the diff hunk, and a computed gap on the timeline.

### Phase C — JetStream handoff, resume, and a safe suggestion

Done. A stopped worker still leaves a JetStream message, and the next delivery finishes the run without repeating finished tool calls. A rollback suggestion stays waiting.

`NOTIFY` is a wake-up, not a queue. If no worker is listening when the insert commits, the notice is discarded. The row sits in `queued` until a later poll. If a worker dies after it has taken the work, the next loop fails that run. JetStream keeps the message until the run reaches `completed` or `failed`, and a new worker can take it again.

The run row stays the record. JetStream carries the handoff.

- Same database transaction as the run insert: write an outbox row with the run id. A publisher sends it to stream `INVESTIGATIONS`, subject `investigations.run.<run id>`, with that run id as the JetStream message id so a repeated publish is one message.
- The worker pulls a durable consumer. In-flight messages stop at `MAX_RUNNING_RUNS`. While a run is still going, the worker extends the ack deadline. It acknowledges only when the run is `completed` or `failed`.
- On delivery the worker claims that run id. A second delivery of a live run does not start a second investigation. A delivery whose `worker_name` heartbeat is gone resumes that run.
- A full queue still returns 429 from the insert, and no message is published. A second Investigate on an active case still returns 409. A failed run stays failed. A new Investigate inserts a new row and a new message.
- `NOTIFY` remains the fallback when `NATS_URL` is empty, so unit tests and a laptop without the broker still run.
- Persist each tool call: name, arguments, status, error, evidence id. Resume loads completed steps and does not repeat a finished CloudWatch query.
- Connector failures retry with backoff and jitter, then record the failure. The rest of the sources are kept.
- A suggested rollback is an approval row: action, target, status `waiting`. No worker calls GitHub, Kubernetes, or Datadog to perform it.
- The case sheet gains a step list. Export of the report can be Markdown generated from the hypothesis, the timeline, status history, and tool steps. The model transcript stays out. A second screen is unnecessary until this sheet is crowded.
- Compose runs NATS with JetStream enabled. The API and the worker receive `NATS_URL`.

Done when the API is up, the worker is stopped, an Investigate still leaves a message in the stream, and starting the worker finishes that run. Done when killing the worker after two tool calls lets the next delivery finish without repeating those two calls, and a rollback suggestion cannot be executed from the product.

### Phase D — Measured quality

Done. The latest live Ollama run over the twenty cases is recorded in `prd/eval-results-2026-12-25.json`. The 18 December run stays in `prd/eval-results-2026-12-17.json`.

- Twenty simulated incidents, each with the cause, the evidence that should be cited, and the tools that should be used. Include the sample checkout case, a missing source, a deploy with no matching logs, and a third-party outage.
- Score cause match, cited-evidence precision, tool choice, finish rate, unsupported findings, and duration. Record token cost when the provider returns it.
- Publish the setup and the numbers. Do not claim a reduction in time to repair.
- A read-only Kubernetes events call is in. A deploy pipeline for this repository still waits until a real environment needs it. GitHub Actions already runs the tests.

Done when the evaluation command prints those scores for the twenty cases, and the README quotes the latest numbers with the date of the run.

## What to say before those phases exist

Accurate today:

"I built an incident investigation agent for on-call engineers. A worker runs a Strands agent with read-only tools against the systems a company enables, including CloudWatch, Datadog, Loki, and GitHub. The agent chooses what to query, stores each result as evidence, and writes a hypothesis that cites those rows. A cause with no stored evidence stays low confidence. It reads one capped commit diff and computes the gap from the timestamps. The last step returns a report object, and a leading cause without an evidence id is rejected. Invalid model text is still stored as the note. When traces are enabled, it reads a trace id and joins a log line to a span. Local files are used when TRACE_URL is empty. Each investigation is an OpenTelemetry span. A tool call and a model turn are child spans. The query and the note stay off the span. Spans are exported when OTEL_EXPORTER_OTLP_ENDPOINT is set. A finished run stores the input and output tokens when the provider reports them, and a dollar cost when the per-million rates are set. A missing count does not get an invented cost. A Datadog, Loki, or GitHub call that is rate limited waits once, at most 2 seconds, and a second limit is stored without the response body. A tool that skips ahead is refused: latency and the error rate, then the logs, then commits and Kubernetes events, then the pull request, then the diff. A pull request is read by commit sha and is not opened or changed. A company can supply SERVICE_DEPENDENCIES. Those edges are not inferred from service names, and a dependency is searchable only when it is named on the case. A source that is not enabled is skipped. The evaluation command can score sample files or one Ollama note per labeled case. One live run is recorded; it does not claim a change in time to repair. Local compose reads a checkout latency file. Last and peak are the `latency_ms` values already on the sample log. A service with no file has no metric. Latency and the error rate are both called before logs. An unset error rate is stored as not queried, and the checkout sample does not invent one. Markdown export includes status history and tool steps; the model transcript is not stored. Kubernetes events and pod status are read for the case service; the call does not restart, scale, or delete. When NATS_URL is set, JetStream redelivers a crashed worker's run, and finished tool calls are not repeated. A rollback suggestion is stored as waiting and is not executed. The run row in Postgres is the case record. Access is the services on the caller's token. The agent cannot change production."

Not accurate today:

- It confirms root cause.
- The published eval scores guarantee model accuracy (they are one run).
- The control plane is Go.

The Go sentence stays inaccurate.
