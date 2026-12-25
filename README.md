# Case file

On-call engineers lose the first minutes of an incident to the same hunt: CloudWatch, Datadog, Loki, and GitHub, then a note written by hand. Case file does that hunt and leaves a record a person can act on.

The alert system still pages. This service writes the investigation. The numbers on the diagram are the order.

<img src="docs/system-design.jpg" alt="System design of Case file. An on-call engineer clicks Investigate. The API checks the token and either queues a run or returns 409. Postgres holds the case and the queue. A worker claims the run and asks the investigation agent. The agent calls read-only searches, reads the lines, and can search again, then writes the note. The worker stores each tool result and the note." width="1000">

## One investigation

1. An engineer opens a case for one owning service. They may also name up to four related services that their token grants. They click Investigate.
2. The API checks the token and the service grant. No token is 401. A service outside the grant, including a related service, is 403. Another service's case is 404.
3. A case that is resolved, or already has a run in progress, is refused with 409. A service that already has 128 waiting runs, unless `MAX_QUEUED_RUNS` says otherwise, is refused with 429. The whole company is refused with 429 at 1000 waiting runs, unless `MAX_QUEUED_COMPANY` says otherwise. Another service can still queue until that company cap.
4. A clear case is queued. The API returns 202. It does not call the model. When `NATS_URL` is set, the same transaction writes an outbox row and the API publishes that run to JetStream. The message stays until the run is completed or failed. When `NATS_URL` is empty, the API notifies a listening worker, and a missed notification still leaves the row for the next poll.
5. A worker, outside that request, claims a batch with `FOR UPDATE SKIP LOCKED`. The batch size is `WORKER_BATCH` (4 unless the environment says otherwise). The batch takes the oldest waiting run of each owning service before a second run from a service already in that batch. It stops when `MAX_RUNNING_RUNS` runs are already in flight (16 unless the environment says otherwise). The claimed row stores that worker's name.
6. The worker sends the case brief to the investigation agent, with the read-only sources this company has enabled. Each source is a different question: logs from CloudWatch, Datadog, Loki, or the local files; recent changes from GitHub; a metric when that tool is on; a trace when `traces` is enabled. A trace call takes a trace id or a log line that contains one, and the result names the span that line joins. It calls them in that order: latency and the error rate, then every log source, then commits and Kubernetes events, then the pull request, then the diff. A pull request is read by commit sha and is not opened or changed. A tool that skips ahead is refused, and that refusal does not count as a search. A source that is not enabled is skipped. A trace waits until the logs have been read. The agent reads the lines and looks again when a line names a version, a host, or a sharper error. It may read the owning service and the related services named on the case. A run stops at `MAX_CONNECTOR_CALLS` (48 unless the environment says otherwise). If the agent writes a note before any search, the worker asks it once to search first. CloudWatch, Datadog, Loki, and GitHub search the lookback ending now when the case started inside it, and from the case start for that same length when it started earlier. Each tool result is stored on the case, at most 2000 characters. A service that is not on the case is refused. The tools cannot change the service.
7. The agent's last step returns a report object. A leading cause without an evidence id is rejected. When that object is missing or rejected, the labeled lines are stored as the note, and an empty note fails the run. Tokens and configured secrets in that note are replaced before it is stored. A tool-call line is dropped. A note that says this run restarted, rolled back, deployed, committed, or pushed keeps the other lines and records that the run did not change the service. The worker also stores a hypothesis row for the leading cause and another for an alternative. Each row cites the evidence ids that support it. A cause with no evidence id stays low confidence and says the evidence is missing. Timestamps in the tool results become a UTC timeline, and the gap between a commit and the first error after it is computed. The note may quote that sentence. A different gap is dropped. Each tool call is stored with its name, arguments, and status. The run is one OpenTelemetry span. Each tool call and each model turn is a child span. Those spans name the case, the run, the tool, and the status. They do not include the query or the note. They are exported when `OTEL_EXPORTER_OTLP_ENDPOINT` is set. A finished run stores the input and output tokens when the model reports them, and a dollar cost when `MODEL_INPUT_PER_MILLION` and `MODEL_OUTPUT_PER_MILLION` are set. A missing count does not get an invented cost. A Datadog, Loki, or GitHub call that is rate limited waits once, at most 2 seconds, and a second limit is stored without the response body. A later delivery of the same run does not repeat a finished call. A connector error is retried with backoff and jitter, then recorded, and the other sources are still read. A note that suggests a rollback stores an approval that stays waiting. Nothing in this product performs that rollback. The case has three screens: Overview, Steps, and Evidence. Steps updates while a run is going. Evidence can filter the stored rows and shows the timeline. Overview can export the hypothesis, the timeline, status history, and tool steps as Markdown. The model transcript is not stored and is not in that export. Evidence stays apart from that prose: symptom, log, timeline, change, hypothesis.
8. The console poll shows the note. A person marks the case mitigated or resolved.

The worker searches and records. It cannot commit, push, restart, or roll back.

Twenty labeled incidents live in the evaluation command. `python -m incident_investigation_agent.eval` lists them. `python -m incident_investigation_agent.eval --results runs.json` prints cause match, cited-evidence precision, tool choice, finish rate, unsupported findings, duration, and token cost when the file records it. `--local` searches the sample files with no model. `--model` asks Ollama for one short note over those same lines. A call that times out is tried once more. A second timeout leaves the note empty. Without a results file the command prints no score.

On 25 December 2026, `python -m incident_investigation_agent.eval --model --write prd/eval-results-2026-12-25.json` used llama3.1 against `examples/` and printed mean cause 0.20, evidence 1.00, tools 1.00, finish 1.00, and unsupported findings 0.00. Mean duration was 10.90 seconds. Token cost was not reported. None of the twenty notes was empty. Four of the twenty causes matched. These figures are one live run. They are not a change in time to repair.

The 18 December run is still in `prd/eval-results-2026-12-17.json`. That run printed mean cause 0.15. Ten of the twenty model calls timed out at 90 seconds and left an empty note.

## What you can measure

| Measure | What the product records |
| --- | --- |
| Time to a note | Each run moves from queued to running to completed or failed, with a start and a finish |
| Cost | Input and output tokens when the model reports them. A dollar cost when the per-million rates are set. No tokens means no cost |
| Who acted | Each status change keeps the name and login. Tool steps keep the search name, arguments, and status. Markdown export includes both. The model transcript is not stored. The case also stores the latest opener, mitigator, and resolver |
| Scope | One owning service per case. Up to four related services, each one on the token. `SERVICE_DEPENDENCIES` is a company-supplied map and is not inferred from names. A checkout case cannot read payments logs unless payments is named and granted |
| Outcome | Open, investigating, mitigated, or resolved, with counts on the case list |
| Evidence | Symptoms, log lines, timeline entries, changes, and hypotheses, kept apart from the prose note |

Severity is `sev1` through `sev4`. Paging stays in the existing alert tool. When `PAGERDUTY_INTAKE_SECRET` is set, `POST /api/intake/pagerduty` opens a case for a mapped service. When `SLACK_INTAKE_SECRET` is set, `POST /api/intake/slack` opens a case for a mapped channel. A repeated id returns that same case. Intake does not start a run and does not post to Slack.

## What the build shows

| Part | In this build |
| --- | --- |
| Search | 4 production systems (CloudWatch, Datadog, Loki, and GitHub), a local log folder, an HTTP search the company already runs, or one module of its own. Datadog can also read one metric named by `DATADOG_METRIC`. MCP, HTTP, traces, local metrics, and Kubernetes stay off until `CONNECTORS` includes them. Local compose includes traces and reads `examples/traces` when `TRACE_URL` is empty. It also reads `examples/k8s` when `KUBERNETES_URL` is empty. The payments file repeats the `1.42.0` deploy line already on the sample log. The call does not restart, scale, or delete. It also reads `examples/metrics`. The checkout file repeats the `latency_ms` values already on the sample log, and the tool reports last and peak from those points. Latency and the error rate are both called before logs. An unset error rate is stored as not queried |
| Model | Amazon Bedrock in production, Ollama locally. OpenAI is available when `MODEL_PROVIDER=openai` and `OPENAI_API_KEY` is set. The console does not change |
| Login | Company identity provider in production (OIDC, PKCE). The demo username and password start only when `APP_ENV=local`. Production refuses to start with `AUTH_MODE=dev` |
| Access | No token is 401. A service the token does not grant is 403. Another service's case is 404 |
| Work split | The API returns immediately. A worker asks the model and writes the note |
| Safety | The worker searches and records. It cannot commit, push, restart, or roll back |
| Trace | Worker lines for one run end with that case id and that run id. The same run is one OpenTelemetry span, exported when `OTEL_EXPORTER_OTLP_ENDPOINT` is set. The span does not include the query or the note |
| Search bound | A connector call that does not finish is failed for that source. The other sources are kept. The run does not stay in progress until the 20-minute timeout |
| Stored errors | A failed run keeps the error with tokens and configured secrets replaced. A connector failure that is not an HTTP response is stored the same way |
| Status history | Open, investigating, mitigated, and resolved are kept in order. A finished run records the return to open. A later edit does not erase the earlier one |
| Queue | Each service may have 128 waiting runs, and the company 1000, unless the environment says otherwise. A further Investigate returns 429. At most 16 runs are in flight. A running or finished run does not count toward the waiting caps |
| Probes | `/api/live` is 200 when the process is up. `/api/ready` is 503 while it waits on the database. `/api/health` reports the worker down only when every heartbeat is missing or stale, and it says how many heartbeats are fresh. `/api/metrics` counts the queue and the fresh workers, and it does not include case text. `/metrics` repeats those counts as Prometheus text |
| Case list | 50 cases a page, newest start first. Older cases loads the next page. A stored finding is at most 2000 characters |
| Case page | The incident note sits under the brief, with how long it took. Below the record, each hypothesis is shown beside the evidence it cites. The record lists status, evidence, and each note in time order |
| Tests | 280 automated tests for access, connectors, the API, the worker, and the command line |
| Stack | Python, FastAPI, Postgres, Alembic, React |

## Run it

Docker Desktop is enough. The API listens while it applies database migrations. `/api/ready` stays 503 until the schema can be read.

```bash
docker compose up --build
```

`docker-compose.yml` is the laptop stack. Its ports listen on localhost only. It mounts the Docker socket so Floci can stand in for CloudWatch. Production does not use this file.

Open http://localhost:8080.

| Username | Password | Services |
| --- | --- | --- |
| `oncall` | `oncall-local` | `checkout-api`, `payments-api` |
| `platform` | `platform-local` | every service |

Choose "Use the checkout sample", open the case, and choose Investigate. When the run finishes, the page shows the incident note and the time it took.

<img src="docs/console.png" alt="Finished checkout case. The incident note and the time it took sit under the brief." width="1000">

```bash
pytest
```

Production sets `APP_ENV=prod`, `MODEL_PROVIDER=bedrock`, and `AUTH_MODE=oidc`, and turns on only the systems this company uses with `CONNECTORS`.

## Connect the systems you have

`CONNECTORS` is the list. Leave out a system this company does not run. A search API you already have is `http`. A system that needs its own code is one module, `CONNECTOR_MODULE`. The steps and the security limits are in [prd/connecting.md](prd/connecting.md).
