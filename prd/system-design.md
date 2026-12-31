# System design

Case file is one investigation product with two replaceable edges: the model, and the tools. A company keeps the case record and swaps those edges.

## Context

```mermaid
flowchart LR
  person[On-call engineer]
  console[Case file console]
  company[Company systems]
  person --> console
  console --> company
```

The person never talks to CloudWatch or GitHub directly through this product. They talk to the case. The worker talks to company systems only through enabled tool plugins.

`APP_ENV=local` puts a directory of log files behind the tools. `APP_ENV=prod` puts CloudWatch, Datadog, Loki, and GitHub behind them. PagerDuty and Slack can open a case when intake is configured. Slack intake posts nothing.

## Containers

```mermaid
flowchart TB
  browser[Browser]
  web[Web nginx]
  api[API FastAPI]
  worker[Worker]
  db[(Postgres)]
  agent[Strands agent]
  model[Model plugin]
  tools[Tool plugins]
  browser --> web
  web -->|/api| api
  api --> db
  worker --> db
  worker --> agent
  agent --> model
  agent --> tools
```

| Piece | Responsibility |
| --- | --- |
| Browser | Sign in, open a case, read the note, change status |
| Web | Static console. Proxies `/api` to the API. Sends the bearer token |
| API | Checks the token and the service grant, then cases, notes, status, and queues an investigation. Does not call the model |
| Worker | Claims a queued run, calls the agent, stores the note |
| Postgres | Cases, evidence, runs, and each status change. Also the job queue, using a row status and `FOR UPDATE SKIP LOCKED` |
| Strands agent | Searches with read-only tools, reads the lines, and can search again. The stored note has tokens replaced, drops a tool-call line, and records that the run did not change the service when the note says it did |
| Model plugin | Ollama or Bedrock |
| Tool plugins | Case file, plus `APP_ENV=local` log folder or `APP_ENV=prod` CloudWatch, Datadog, Loki, and GitHub |

## What happens when someone clicks Investigate

```mermaid
sequenceDiagram
  actor Person
  participant Console
  participant API
  participant DB as Postgres
  participant Worker
  participant Model as Investigation agent
  participant Logs as Enabled tools
  Person->>Console: Investigate
  Console->>API: POST /api/incidents/{id}/investigate with bearer token
  API->>DB: insert run status=queued
  API-->>Console: 202 Accepted
  loop every 2 seconds while queued or running
    Console->>API: GET /api/incidents/{id}
  end
  Worker->>DB: claim queued runs, one service first
  Worker->>Model: case brief and the read-only search tools
  loop until the note, or the search limit
    Model->>Logs: a query the model chooses, for the owner or a related service
    Logs-->>Model: lines, or a miss
    Worker->>DB: store that tool result
  end
  Model-->>Worker: incident note
  Worker->>DB: save note, hypothesis rows, UTC timeline, tool steps, status=completed
  Console->>API: GET /api/incidents/{id}
  API-->>Console: note, evidence, hypotheses, run status
```

Worker lines written while that run is in progress end with `case=<incident id> run=<run id>`. A connector call on another thread keeps the same pair. `worker ready` does not, because no run is in progress.

The same run is one OpenTelemetry span, `investigation`. A tool call is a child span `tool`. A model turn is a child span `model`. The investigation span has `case.id`, `run.id`, and `incident.service`. A tool span has `tool.name` and `tool.status`. A model span has `model.provider`. Nothing else from the case is on the span. The worker exports those spans when `OTEL_EXPORTER_OTLP_ENDPOINT` is set. The collector is not part of this repository.

A finished run stores `input_tokens` and `output_tokens` when the model reports them. `cost_usd` is those counts times `MODEL_INPUT_PER_MILLION` and `MODEL_OUTPUT_PER_MILLION`. Both rates at zero leave the cost empty. The note is not an input to that arithmetic.

A Datadog, Loki, or GitHub response of 429, or a GitHub 403 that still carries a rate-limit header, waits once. The wait is `Retry-After` or the reset time, and it is at most 2 seconds. The call then tries again. A second limit is stored as a sentence and the response body is dropped.

The text sent to the model is not the title alone. The worker builds it from the case:

```text
Incident: <title>
Service: <service>
Severity: <severity>
Started: <started at>
What we know: <summary>
Evidence already recorded:
- ...
Searches run before this note is written.
```

The worker removes that last line before the model call and tells the agent to search, then write the note. The `Started` line is the case time those searches use. CloudWatch, Datadog, Loki, and GitHub keep the lookback ending now when that time falls inside it. When the case started earlier, the search begins there and runs for the same length, so a late investigation still reads the hour the errors began. The agent chooses the query and can search again after it reads a line. A tool that skips ahead is refused. The order is latency and the error rate, then the logs, then commits and Kubernetes events, then the pull request, then the diff. A pull request is read by commit sha and is not opened or changed. `SERVICE_DEPENDENCIES` is a company-supplied map. The prompt names those edges for services on the case. Names are never inferred. A dependency is searchable only when it is named on the case. A source that is not enabled is skipped. A refused step does not count as a search. Each tool result is stored, at most 2000 characters. A service that is not on the case is refused. Local logs read `LOG_DIR/<service>` and have no time index. In the local stack a checkout case reads `/app/examples/logs/checkout-api/api.log`. A case for another service cannot read that directory.

## Plugin shape

One function runs an investigation: `investigate_text`. The console worker and the command line both call it. It asks the investigation agent to search with the enabled tools, stores each tool result, and keeps the agent's note.

```text
case brief -----> investigation agent <---> read-only search tools -----> evidence
                         |
                         +---- note
```

Target layout, so a company can add a system without editing the console:

```text
src/incident_investigation_agent/
  services/investigation.py      claim a run and keep the agent's note
  services/agent.py              the investigation agent and its search tools
  services/gather.py             the older fixed query list, still used by search tests
  infrastructure/llm.py          chooses ollama or bedrock
  infrastructure/logs.py         local log search
  infrastructure/connectors/
    catalog.py                   the list gather reads
    local_logs.py                APP_ENV=local
    local_metrics.py             optional, CONNECTORS includes local_metrics
    cloudwatch.py                APP_ENV=prod
    datadog.py                   APP_ENV=prod
    loki.py                      APP_ENV=prod
    github.py                    APP_ENV=prod
    traces.py                    optional, CONNECTORS includes traces
    kubernetes.py                optional, CONNECTORS includes kubernetes
    mcp.py                       optional, CONNECTORS includes mcp
    http_api.py                  optional, CONNECTORS includes http
    registry.py                  the same list, as Strands tools
```

A connector is a name plus one or more read-only searches. Built-ins are in the catalog. `http`, `mcp`, `traces`, `local_metrics`, and `kubernetes` stay off until `CONNECTORS` names them. `CONNECTOR_MODULE` adds one `Connector` at startup. Gather does not keep a second map. How a company connects a system, and what the worker will not do, is in [connecting](connecting.md).

The same module can also expose `tools_for`. Investigate does not call it. The search function is the path that runs.

`APP_ENV=local` enables `local_logs`. `APP_ENV=prod` enables `cloudwatch`, `datadog`, `loki`, and `github`. `CONNECTORS=cloudwatch,github` replaces that default. An unknown name fails at startup with the list of known names. A connector whose setting is missing returns that missing name from the tool, and the case stays usable.

A call that is still running after `CONNECTOR_TIMEOUT_SECONDS` (15 by default) is recorded as unchecked for that source. CloudWatch, Datadog, Loki, and GitHub use the same limit on the socket. The other sources are kept, and the worker moves on to the note. The run does not stay in progress until `RUN_TIMEOUT_MINUTES`.

A failed run stores `error` with tokens removed. Bearer tokens, GitHub tokens, AWS access key ids, a password written in a URL, and the Datadog, Loki, GitHub, trace, and database secrets from this process are replaced with `[redacted]` before the row is written. CloudWatch applies the same replacement when its client raises, so a failure that is not an HTTP response is not saved raw.

The worker writes evidence into this product's database. It does not write back to the company's other systems.

## Data the case stores

Column types, keys, the partial unique index, and the use cases that write each relation are specified in [schema design](schema-design.md). Summary:

```text
incidents
  id, title, summary, service, severity, status, started_at

evidence
  incident_id, kind, summary, source, recorded_at
  kind: symptom | log | timeline | change | hypothesis

investigation_runs
  incident_id, status, provider, model_name, report, error
  status: queued | running | completed | failed

status_changes
  incident_id, from_status, to_status, actor, actor_name, changed_at
```

One case may have many runs. The console shows the latest. One case may have at most one queued or running run. The deployment refuses a new run when that service already has `MAX_QUEUED_RUNS` queued runs (128 by default), and when the company already has `MAX_QUEUED_COMPANY` queued runs (1000 by default). Another service is counted on its own until the company cap. A running or finished run does not count toward those bounds. Workers claim at most `WORKER_BATCH` runs (4 by default) and stop while `MAX_RUNNING_RUNS` runs are in flight (16 by default). A committed insert notifies `investigation_queued`. The claimed row stores `worker_name`. A running row whose named heartbeat is missing or stale is failed on the next loop. `RUN_TIMEOUT_MINUTES` still bounds a worker that is beating and stuck. Each status edit is kept. The incident row still stores the latest opener, mitigator, and resolver. The case also stores related services, at most `MAX_RELATED_SERVICES` (4 by default), each one granted to the opener. The owner remains `incidents.service`.

External systems are not copied into Postgres wholesale. A connector returns the lines or commits the fixed queries asked for, and the worker stores each matching line. A line longer than 2000 characters keeps its start and ends with `...`. The case list returns 50 cases at a time, newest start first.

## Deployment shapes

Local, one company, one laptop:

```text
docker compose     laptop file only, ports on 127.0.0.1
  postgres         password investigator, not a production database
  api + worker     MODEL_PROVIDER=ollama
                   OLLAMA_HOST=http://host.docker.internal:11434
  web              http://localhost:8080
  floci            Docker socket, so it can stand in for CloudWatch
Ollama on the host, any pulled tool-capable model
```

Production, that company's cloud:

```text
same images
MODEL_PROVIDER=bedrock
AWS credentials from the task role or a secret
DATABASE_URL from a secret
LOG_DIR or CONNECTORS pointed at that company's systems
web behind the company's HTTPS endpoint
```

The console, API, worker, and schema stay the same. The company changes environment variables and which connector packages are enabled.

`/api/live` returns 200 when the API process is serving. It does not open the database. `/api/ready` returns 503 until `incidents` can be read, including while migrations are still retrying. `/api/health` is the operator view: the database, whether any worker heartbeat is fresh, and how many are fresh. Each process writes its own row, named from the host and the process id, and a stop deletes only that row. A stale row does not add to the count. When the database cannot be read, that count is omitted. `/api/metrics` counts the queue, the runs that finished in the last hour, and the fresh heartbeats. It returns no case text and no host name, and it stays 503 until the schema can be read. `/metrics` repeats those counts as Prometheus text. An empty queue omits the oldest-wait gauge. The worker gauge stays when the count is zero. The API does not push them, and that path stays 503 until the schema can be read. The console proxy forwards `/metrics` to the API. The container health check uses liveness, so a database that is still starting does not look like a dead process.

## What is intentionally not in the design yet

- A bus between API replicas. Workers poll Postgres. A second worker is safe: the claim uses `SKIP LOCKED`, and each process keeps its own heartbeat.
- Write access to GitHub, Kubernetes, or Datadog. A later approval record would sit between the agent and any write.
- A hosted multi-tenant control plane. Each company runs its own database.
