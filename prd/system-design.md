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

`APP_ENV=local` puts a directory of log files behind the tools. `APP_ENV=prod` puts CloudWatch, Datadog, Loki, and GitHub behind them. Slack and PagerDuty are not connected.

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
| Strands agent | One model call after the searches finish. That call has no tools. The stored note has tokens replaced, drops a tool-call line, and records that the run did not change the service when the note says it did |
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
  participant Model as Ollama or Bedrock
  participant Logs as Enabled tools
  Person->>Console: Investigate
  Console->>API: POST /api/incidents/{id}/investigate with bearer token
  API->>DB: insert run status=queued
  API-->>Console: 202 Accepted
  loop every 2 seconds while queued or running
    Console->>API: GET /api/incidents/{id}
  end
  Worker->>DB: claim queued runs, one service first
  Worker->>Logs: timeout, timed out, 500, and a few words from the brief
  Logs-->>Worker: matching lines
  Worker->>Logs: one word or code from the log message or the commit subject
  Logs-->>Worker: any further lines
  Worker->>DB: store each matching line, one timeline line naming the span, one naming the words, one naming how many lines came back, one naming the empty queries, and one naming the queries that did not finish
  Worker->>Model: brief, the span, the words, the counts, the empty queries, the queries that did not finish, matching lines, and sources that were not checked
  Model-->>Worker: incident note
  Worker->>DB: save note, status=completed
  Console->>API: GET /api/incidents/{id}
  API-->>Console: note, evidence, run status
```

Worker lines written while that run is in progress end with `case=<incident id> run=<run id>`. A connector call on another thread keeps the same pair. `worker ready` does not, because no run is in progress.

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

The worker removes that last line before the model call. The searches have already run. The `Started` line is the case time those searches use. CloudWatch, Datadog, Loki, and GitHub keep the lookback ending now when that time falls inside it. When the case started earlier, the search begins there and runs for the same length, so a late investigation still reads the hour the errors began. A search that finishes stores one timeline line naming that span, and the note is told the same sentence. A source that was not checked does not get the line. Local logs and MCP have no time index, so they do not get one either. A log search that finishes also stores one timeline line naming the words it queried, and the note is told that sentence. A query that did not finish is left off. A query that finished with no lines stores one timeline line naming those words, and the note is told that sentence instead of the internal miss name. A query that timed out or failed stores one timeline line naming those words, and the note is told that sentence. A query that returned a line, or that finished with no lines, is left off. A source that was not checked does not get that line. A query that returned a line also stores one timeline line naming how many lines came back, and the note is told that sentence. Queries with the same count that sit together share a clause. When the count is 20, the line says that is the most this search keeps. A query that returned no lines, or that did not finish, is left off that line. GitHub and the Datadog metric do not get these lines. Local logs and MCP do. When `DATADOG_METRIC` is set, Datadog is also asked once for that metric over the same span. The case stores last and peak as a symptom. A query that does not name this service is not called. Local logs read `LOG_DIR/<service>` and have no time index. In the local stack a checkout case reads `/app/examples/logs/checkout-api/api.log`. A case for another service cannot read that directory.

## Plugin shape

One function runs an investigation: `investigate_text`. The console worker and the command line both call it. It gathers, stores the lines, then asks `build_note_agent` for one reply. That agent has no tools.

```text
case brief -----> gather -----> matching lines -----> one follow-up query -----> note model -----> incident note
enabled connectors -----^
```

Target layout, so a company can add a system without editing the console:

```text
src/incident_investigation_agent/
  services/investigation.py      gather, store lines, write the note
  services/agent.py              the note model, with no tools
  services/gather.py             the fixed query list and the fan-out
  infrastructure/llm.py          chooses ollama or bedrock
  infrastructure/logs.py         local log search
  infrastructure/connectors/
    catalog.py                   the list gather reads
    local_logs.py                APP_ENV=local
    cloudwatch.py                APP_ENV=prod
    datadog.py                   APP_ENV=prod
    loki.py                      APP_ENV=prod
    github.py                    APP_ENV=prod
    mcp.py                       optional, CONNECTORS includes mcp
    http_api.py                  optional, CONNECTORS includes http
    registry.py                  the same list, as Strands tools
```

A connector is a name plus one or more read-only searches. Built-ins are in the catalog. `http` and `mcp` stay off until `CONNECTORS` names them. `CONNECTOR_MODULE` adds one `Connector` at startup. Gather does not keep a second map. How a company connects a system, and what the worker will not do, is in [connecting](connecting.md).

The same module can also expose `tools_for`. Investigate does not call it. The search function is the path that runs.

`APP_ENV=local` enables `local_logs`. `APP_ENV=prod` enables `cloudwatch`, `datadog`, `loki`, and `github`. `CONNECTORS=cloudwatch,github` replaces that default. An unknown name fails at startup with the list of known names. A connector whose setting is missing returns that missing name from the tool, and the case stays usable.

A call that is still running after `CONNECTOR_TIMEOUT_SECONDS` (15 by default) is recorded as unchecked for that source. CloudWatch, Datadog, Loki, and GitHub use the same limit on the socket. The other sources are kept, and the worker moves on to the note. The run does not stay in progress until `RUN_TIMEOUT_MINUTES`.

A failed run stores `error` with tokens removed. Bearer tokens, GitHub tokens, AWS access key ids, a password written in a URL, and the Datadog, Loki, GitHub, and database secrets from this process are replaced with `[redacted]` before the row is written. CloudWatch applies the same replacement when its client raises, so a failure that is not an HTTP response is not saved raw.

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
