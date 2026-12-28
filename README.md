# Case file

When production breaks, the first minutes go to the same hunt: CloudWatch, Datadog, Loki, and GitHub, then a note written by hand. Case file does that hunt and leaves a record a person can act on.

Your alert tool still pages. Case file writes the investigation. The numbers on the diagram are the order of that path.

<img src="docs/system-design.jpg" alt="System design of Case file. An on-call engineer clicks Investigate. The API checks the token and either queues a run or returns 409. Postgres holds the case and the queue. A worker claims the run and asks the investigation agent. The agent calls read-only searches, reads the lines, and can search again, then writes the note. The worker stores each tool result and the note." width="1000">

The worker searches and records. It cannot commit, push, restart, or roll back.

## How a run works

1. An engineer opens a case for one owning service, names up to four related services their token grants, and clicks **Investigate**.
2. The API checks the token and the grant, then queues the run or refuses it.
3. A worker claims the run, searches the enabled sources, and writes the note.
4. The console shows the note. A person marks the case mitigated or resolved.

### Access

Sign-in is required.

| Check | Result |
| --- | --- |
| No token | 401 |
| A service outside the grant, including a related service | 403 |
| Another service's case | 404 |
| Case already resolved, or a run already queued or running | 409 |
| 128 waiting runs for that service, unless `MAX_QUEUED_RUNS` says otherwise | 429 |
| 1000 waiting runs for the company, unless `MAX_QUEUED_COMPANY` says otherwise | 429 |

Another service can still queue until that company cap. Severity is `sev1` through `sev4`.

### Queue

A clear case is stored and the API returns 202. The request does not call the model.

When `NATS_URL` is set, the same transaction writes an outbox row and publishes the run to JetStream. The message stays until the run is completed or failed. When `NATS_URL` is empty, the API notifies a listening worker. A missed notification still leaves the row for the next poll.

A worker claims a batch with `FOR UPDATE SKIP LOCKED`. `WORKER_BATCH` is 4 unless the environment says otherwise. The batch takes the oldest waiting run of each owning service before a second run from a service already in that batch. It stops when `MAX_RUNNING_RUNS` runs are already in flight (16 unless the environment says otherwise). The claimed row stores that worker's name.

A later delivery of the same run does not repeat a finished tool call. A connector error is retried with backoff and jitter, then recorded. The other sources are still read.

### Search

The worker sends the case brief to the investigation agent, with the read-only sources this company has enabled. Each source is a different question:

- logs from CloudWatch, Datadog, Loki, or the local files
- recent changes from GitHub
- a metric, when that tool is on
- a trace, when `traces` is enabled

A trace call takes a trace id, or a log line that contains one. The result names the span that line joins. A trace waits until the logs have been read.

The agent calls sources in this order: latency and the error rate, then every log source, then commits and Kubernetes events, then the pull request, then the diff. A pull request is read by commit sha. It is not opened or changed. A tool that skips ahead is refused, and that refusal does not count as a search. A source that is not enabled is skipped.

The agent reads the lines and looks again when a line names a version, a host, or a sharper error. It may read the owning service and the related services named on the case. A service that is not on the case is refused. A run stops at `MAX_CONNECTOR_CALLS` (48 unless the environment says otherwise). If the agent writes a note before any search, the worker asks it once to search first.

CloudWatch, Datadog, Loki, and GitHub search the lookback ending now when the case started inside it. When the case started earlier, they search from that start for the same length. Each tool result is stored on the case, at most 2000 characters.

A Datadog, Loki, or GitHub call that is rate limited waits once, at most 2 seconds. A second limit is stored without the response body. A connector call that does not finish fails for that source. The other sources are kept. The run does not stay in progress until the 20-minute timeout.

### What the case stores

The agent's last step returns a report object. A leading cause without an evidence id is rejected. When that object is missing or rejected, the labeled lines are stored as the note. An empty note fails the run.

Before the note is stored, tokens and configured secrets are replaced, and a tool-call line is dropped. A note that says this run restarted, rolled back, deployed, committed, or pushed keeps the other lines and records that the run did not change the service.

The worker also stores:

- a hypothesis row for the leading cause, and another for an alternative, each citing the evidence ids that support it
- low confidence, and a missing-evidence line, when a cause cites no evidence id
- a UTC timeline from timestamps in the tool results
- the computed gap between a commit and the first error after it; the note may quote that sentence, and a different gap is dropped
- each tool call, with its name, arguments, and status
- input and output tokens when the model reports them, and a dollar cost when `MODEL_INPUT_PER_MILLION` and `MODEL_OUTPUT_PER_MILLION` are set; a missing count stays empty
- a waiting approval when the note suggests a rollback; nothing in this product performs that rollback

Evidence stays apart from the prose: symptom, log, timeline, change, and hypothesis.

The run is one OpenTelemetry span. Each tool call and each model turn is a child span. Those spans name the case, the run, the tool, and the status. They leave out the query and the note. They are exported when `OTEL_EXPORTER_OTLP_ENDPOINT` is set.

The case has three screens. **Overview** keeps the note, the hypotheses, the gap, and a Markdown export of the hypothesis, the timeline, status history, and tool steps. **Steps** lists each tool call and updates while a run is going. **Evidence** can filter the stored rows and shows the timeline. The model transcript is not stored and is not in that export.

## Evaluation

Twenty labeled incidents live in the evaluation command.

```bash
python -m incident_investigation_agent.eval
python -m incident_investigation_agent.eval --results runs.json
python -m incident_investigation_agent.eval --local
python -m incident_investigation_agent.eval --model
```

The first command lists the cases and prints no score. `--results` scores a file you already have: cause match, cited-evidence precision, tool choice, finish rate, unsupported findings, duration, and token cost when the file records it. `--local` searches the sample files with no model. `--model` asks Ollama for one short note over those same lines. A call that times out is tried once more. A second timeout leaves the note empty.

On 25 December 2026, `python -m incident_investigation_agent.eval --model --write prd/eval-results-2026-12-25.json` used llama3.1 against `examples/`:

| Measure | Result |
| --- | ---: |
| Mean cause | 0.20 |
| Evidence | 1.00 |
| Tools | 1.00 |
| Finish | 1.00 |
| Unsupported findings | 0.00 |
| Mean duration | 10.90 seconds |
| Token cost | not reported |
| Empty notes | 0 of 20 |
| Causes matched | 4 of 20 |

These figures are one live run. They are not a change in time to repair.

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

Paging stays in the existing alert tool. When `PAGERDUTY_INTAKE_SECRET` is set, `POST /api/intake/pagerduty` opens a case for a mapped service. When `SLACK_INTAKE_SECRET` is set, `POST /api/intake/slack` opens a case for a mapped channel. A repeated id returns that same case. Intake does not start a run and does not post to Slack.

## What the build shows

| Part | In this build |
| --- | --- |
| Search | CloudWatch, Datadog, Loki, GitHub, a local log folder, an HTTP search the company already runs, or one module of its own. Details are under [Sources](#sources) |
| Model | Amazon Bedrock in production, Ollama locally. OpenRouter is available on this laptop. OpenAI is available when `MODEL_PROVIDER=openai` and `OPENAI_API_KEY` is set. The console does not change |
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

### Sources

Production search covers four systems: CloudWatch, Datadog, Loki, and GitHub. Datadog can also read one metric named by `DATADOG_METRIC`. MCP, HTTP, traces, local metrics, and Kubernetes stay off until `CONNECTORS` includes them.

Local compose includes traces and reads `examples/traces` when `TRACE_URL` is empty. It reads `examples/k8s` when `KUBERNETES_URL` is empty. The payments file repeats the `1.42.0` deploy line already on the sample log. The Kubernetes call does not restart, scale, or delete.

Compose also reads `examples/metrics`. The checkout file repeats the `latency_ms` values already on the sample log, and the tool reports last and peak from those points. Latency and the error rate are both called before logs. An unset error rate is stored as not queried.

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

Choose **Use the checkout sample**, open the case, and choose **Investigate**. When the run finishes, the page shows the incident note and the time it took.

<img src="docs/console.png" alt="Finished checkout case. The incident note and the time it took sit under the brief." width="1000">

```bash
pytest
```

Production sets `APP_ENV=prod`, `MODEL_PROVIDER=bedrock`, and `AUTH_MODE=oidc`, and turns on only the systems this company uses with `CONNECTORS`.

## Connect the systems you have

`CONNECTORS` is the list. Leave out a system this company does not run. A search API you already have is `http`. A system that needs its own code is one module, `CONNECTOR_MODULE`. The steps and the security limits are in [prd/connecting.md](prd/connecting.md).

Day-to-day use is in the [user manual](prd/user-manual.md).
