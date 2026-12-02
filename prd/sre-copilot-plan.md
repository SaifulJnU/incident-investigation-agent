# On-call SRE copilot plan

This file compares the running repository with the target product: an evidence-driven investigation system for on-call engineers. It is a plan. It does not change the product.

Repository name stays `incident-investigation-agent`. The console still says Case file. The positioning name is **AI-powered On-Call SRE Copilot**: an agent that reads logs, metrics, deploys, and code changes, then writes a hypothesis that names its evidence. It does not confirm a root cause, and it does not change production.

The API stays Python and FastAPI. The case record stays the `investigation_runs` row: that row is the 409, the 429, the evidence, and the screen. NATS JetStream is added in front of that row as the durable handoff. A missed `NOTIFY` is gone; a JetStream message stays until the run finishes. A Go rewrite stays out. The package layout can hold the missing features.

## Score

48 items from the spec. Each is done, partial, not started, or declined.

| State | Count | Meaning |
| --- | ---: | --- |
| Done | 21 | The behavior is in this repository and is what a run does today |
| Partial | 12 | A weaker version exists. The spec's version is still to build |
| Not started | 12 | No implementation |
| Declined | 3 | A different design, kept only if a later measurement says the current one failed |

Done is 21 of 48. Partial work covers another 12. Phase A is in the product: a hypothesis cites evidence ids, and a cause with none stays low confidence. Timeline correlation, checkpoint, and evaluation are still open.

## What is done

| Item | Where it lives |
| --- | --- |
| Case with severity, status, owner, and who opened, mitigated, or resolved it | `incidents`, `status_changes` |
| Up to four related services, each checked against the caller's grant | `incident_services`, incident routes |
| The run row is the job record. `NOTIFY` wakes a worker that is already listening. Claim is fair by owning service. Caps return 429 | `investigation_runs`, `worker.py`, `queue_wake.py` |
| A second Investigate on the same case returns 409 while one run is queued or running | partial unique index `uq_incident_active_run` |
| A dead worker's run is failed and the slot is freed. A run past 20 minutes is failed | `release_orphaned_runs`, `release_stale_runs` |
| Tools are read-only. The note cannot claim this run restarted, rolled back, or deployed the service | connector modules, `keep_note` |
| Each connector call has a timeout. A run has a tool-call cap (`MAX_CONNECTOR_CALLS`, default 48) | connector clients, `SearchBudget` |
| The model chooses the tool and the query. If it skips a listed source or a named service, the worker sends it back once | `services/agent.py` |
| Evidence is stored apart from the note, with a kind and a source. `observed_at` is the earliest timestamp in that text | `evidence` |
| A leading cause and an alternative are hypothesis rows. Each cites evidence ids. Confidence is a rule on those ids. Status stays `hypothesis` | `hypotheses`, `hypothesis_evidence`, `services/hypothesis.py` |
| A person marks mitigated or resolved. The agent does not | status routes, console |
| Production login is OIDC. Access is the services on the token, plus an admin role | `infrastructure/auth.py` |
| Model plug: Ollama, Amazon Bedrock, and OpenRouter for this laptop | `infrastructure/llm.py` |
| Connectors exist for CloudWatch, Datadog logs, one Datadog metric, Loki, GitHub commit subjects, local files, one HTTP search, and one MCP search | `infrastructure/connectors/` |
| React console: sign-in, case list, case sheet, Investigate, evidence, status | `web/src` |
| Local stack, migrations, tests on GitHub Actions, and Prometheus text at `/metrics` | Compose, Alembic, `.github/workflows/tests.yml` |

A local run of "Checkout across sources" used both CloudWatch and the sample log file, then read `payments-api`, then followed the `1.42.0` deploy line. CloudWatch had no events. The sample file had the vault timeout. That is a real multi-source investigation. It is not yet the spec's report.

## What is only partial

| Spec item | What exists | What is missing |
| --- | --- | --- |
| Multi-step investigation | The model picks tools. One reminder covers a skipped source or service | No coded policy such as "metrics first, then logs, then deploys, then the diff". The model can still stop early |
| GitHub | Commit sha, time, and subject for the service repository, inside the case window | No file diff, no pull request, no "this commit changed the pool size" |
| Metrics | One Datadog query, only when `DATADOG_METRIC` is set. The tool can return last and peak | The agent is not required to start from latency and error rate. Local compose does not run Datadog |
| Time | Searches use the case start and a lookback. Commit lines include a timestamp. Evidence `observed_at` is the earliest timestamp in the tool text. `recorded_at` stays the write time | No table of events on one clock, and no statement that the deploy preceded the errors by N minutes |
| Service relationships | The case names related services the caller may read | No dependency map. `payments-api` has no sample log folder, so that search reports a missing directory |
| Audit | Status changes record actor and time | Tool calls are not a queryable audit log. Schema design already says the model transcript is not stored |
| Retries | CloudWatch client retries twice. A failed run stays failed. A new Investigate inserts a new row | No backoff with jitter per connector |
| Rate limits | The queue returns 429 when it is full | Upstream Datadog, Loki, and GitHub limits are not handled |
| Live investigation view | The case sheet polls and evidence appears while the run is in progress | No step list with tool name, arguments, status, and error |
| The 02:15 scenario | The sample log contains the 500, the vault timeout, and the payments deploy | The same run does not also show a metric, a trace, and the commit diff |

## What is not started

1. Reading a commit diff, limited to files that can explain the symptom.
2. Traces. No connector reads a trace id or joins a log line to a span.
3. A timeline that places the deploy, the first error, and the latency jump on one UTC clock.
4. Checkpoint and resume. Today a crash fails the run. Finished tool results are already in `evidence`, but the next run starts over and does not reuse them as a checkpoint.
5. NATS JetStream as the durable handoff. Today a worker that is down at commit time never receives `NOTIFY`. The row waits until some worker polls.
6. Schema validation of the report. Invalid model text is stored as a note, or the run fails when the note is empty. Hypothesis rows are validated. The note itself is still prose.
7. An approval record for a suggested rollback. The product correctly refuses to perform one. It does not yet store "proposed, waiting for a person".
8. An evaluation set of simulated incidents with a known cause, plus scores for cause, evidence, tool choice, finish rate, unsupported findings, duration, and cost.
9. The four screens: overview, live steps, evidence explorer, and an exportable report. The case sheet now shows hypotheses beside cited evidence.
10. OpenTelemetry spans for the investigation itself.
11. Kubernetes.
12. Cost per run.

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
| Screens | New sections on the case sheet first. A separate route only when the sheet is too large |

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

This is the 02:15 scenario's missing half.

- GitHub tool gains a read of the changed files for one commit, capped in size.
- A timeline builder parses timestamps already returned by logs, metrics, and commits, normalizes them to UTC, and stores ordered events.
- The correlation sentence is computed: "commit abc123 at 02:02, first database timeout at 02:07". The model may quote that sentence. It may not invent a different gap.
- Related services stay a grant list. A dependency map waits until a company can supply one. Do not infer a map from service names.
- Local compose grows a `payments-api` sample log so the related-service search returns lines.

Done when one local incident shows the sample log, the commit, the diff hunk, and a computed gap on the timeline.

### Phase C — JetStream handoff, resume, and a safe suggestion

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
- The case sheet gains a step list. Export of the report can be Markdown generated from the hypothesis and the timeline. A second screen is unnecessary until this sheet is crowded.
- Compose runs NATS with JetStream enabled. The API and the worker receive `NATS_URL`.

Done when the API is up, the worker is stopped, an Investigate still leaves a message in the stream, and starting the worker finishes that run. Done when killing the worker after two tool calls lets the next delivery finish without repeating those two calls, and a rollback suggestion cannot be executed from the product.

### Phase D — Measured quality

- Twenty simulated incidents, each with the cause, the evidence that should be cited, and the tools that should be used. Include the sample checkout case, a missing source, a deploy with no matching logs, and a third-party outage.
- Score cause match, cited-evidence precision, tool choice, finish rate, unsupported findings, and duration. Record token cost when the provider returns it.
- Publish the setup and the numbers. Do not claim a reduction in time to repair.
- Kubernetes and a deploy pipeline wait until a real environment needs them. GitHub Actions already runs the tests.

Done when the evaluation command prints those scores for the twenty cases, and the README quotes the latest numbers with the date of the run.

## What to say before those phases exist

Accurate today:

"I built an incident investigation agent for on-call engineers. A worker runs a Strands agent with read-only tools against the systems a company enables, including CloudWatch, Datadog, Loki, and GitHub. The agent chooses what to query, stores each result as evidence, and writes a hypothesis that cites those rows. A cause with no stored evidence stays low confidence. The run row in Postgres is the case record. Access is the services on the caller's token. The agent cannot change production."

Not accurate today:

- It confirms root cause.
- It inspects the code change, not only the commit subject.
- It correlates a timeline by itself.
- It resumes a crashed investigation from a checkpoint.
- It has a measured accuracy on a labeled incident set.
- The control plane is Go.
- A crashed worker's investigation is redelivered by NATS. Today the wake-up is `NOTIFY`, and a dead worker's run is failed.

The Go sentence stays inaccurate. The NATS sentence becomes accurate after Phase C. The others become accurate only after the phase that builds them.
