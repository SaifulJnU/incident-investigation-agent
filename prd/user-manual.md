# User manual

Case file can run on a laptop or in a company's own cloud. The console is the same. The model and the tools change with the environment.

## What you need

- Docker Desktop, for the console, API, worker, and Postgres.
- For a local model: [Ollama](https://ollama.com/) on the same machine, with a model that can call tools. `llama3.1` is the default.
- For production: an AWS account with Bedrock model access, and credentials the worker can use. No Ollama requirement in that mode.
- Python 3.10 or newer, only if you run the CLI or the tests outside Docker.

## Run locally

From the repository root:

```powershell
docker compose up --build
```

Open http://localhost:8080. Sign in before the case list loads.

Local compose is not the company identity provider. It accepts two development accounts:

| Username | Password | May open |
| --- | --- | --- |
| `oncall` | `oncall-local` | `checkout-api`, `payments-api` |
| `platform` | `platform-local` | every service |

A person signed in as `oncall` cannot open or read a case for another service. The case form can also name related services, separated by commas. Each one has to be on that person's grant, and a case keeps at most four. Local compose sets `SERVICE_DEPENDENCIES=checkout-api=payments-api`. When you type an owning service that has a configured edge, the form fills the related field from that map. The map is company config. It is not inferred from the service name. The agent still cannot search a dependency until it is named on the case. With `APP_ENV=local`, Investigate searches `LOG_DIR/<service>` for the owner and for each related service. With `APP_ENV=prod`, it searches those services in CloudWatch, Datadog, Loki, and GitHub. The owner is searched with the full word list. A related service is searched for timeout, timed out, 500, and any version or status code in the brief.

The API listens on http://localhost:8000. The compose file sets `MODEL_PROVIDER=ollama` itself, so a Bedrock setting in your shell does not leak into this stack. Ollama must be running on the host. The worker reaches it at `http://host.docker.internal:11434`.

Pull the default model once:

```powershell
ollama pull llama3.1
```

Use another pulled model by starting compose with `OLLAMA_MODEL` set to that tag.

### Walk through the sample

The image includes `examples/logs/checkout-api/api.log` and a trace for that timeout under `examples/traces`. Local compose reads the trace when `TRACE_URL` is empty. It also reads `examples/metrics` and, when `KUBERNETES_URL` is empty, `examples/k8s`. A person must sign in first. Local compose accepts username `oncall` with password `oncall-local`.

1. Sign in as `oncall`. On the console, choose **Use the checkout sample**. That only fills the form.
2. Choose **Open case**. The case is stored in Postgres.
3. Choose **Investigate**. Overview polls until the run is completed or failed. **Steps** lists each tool call while that run is going.
4. Read the incident note on **Overview**. **Evidence** lists the stored lines and the timeline, and can filter them. A useful run quotes something that is in `api.log` and was not in the form, such as `card vault timeout`.
5. Choose **Mark mitigated** when the immediate harm has stopped, then **Mark resolved** when the case is done. Investigate stays disabled after resolved.

**Add a note** writes a fact you already know. It does not call the model. Kind chooses where it appears: timeline, hypotheses, or log lines.

### If Investigate fails

| What you see | What to do |
| --- | --- |
| Unable to locate credentials | The worker is on Bedrock. Local compose should log `provider=ollama`. Recreate the api and worker after confirming `MODEL_PROVIDER` is `ollama` in `docker-compose.yml`. |
| Connection errors to port 11434 | Start Ollama on the host. From the host, `http://localhost:11434` should answer. |
| The timeline has no log lines | The worker found no matching line to keep. The note should say that. A failed run stores the error instead of a note. |
| This run passed the time limit before it finished. | The run stayed `running` longer than `RUN_TIMEOUT_MINUTES` (20 unless the environment says otherwise), usually because the worker crashed. The case is open again. Investigate again. |
| The worker stopped before this run finished. | A deploy or a stop released the run this worker still held. The case is open again. Investigate again. A run that is still `running` refuses a new Investigate until one of these two messages is stored. |
| The investigation queue for this service is full | Wait until a queued run for that service starts. Each service holds 128 waiting runs unless `MAX_QUEUED_RUNS` says otherwise. Another service can still be investigated until the company waiting list is full. | 
| The investigation queue is full | Wait until any queued run starts. The company holds 1000 waiting runs unless `MAX_QUEUED_COMPANY` says otherwise. A batch takes the oldest waiting run of each service before a second run from a service already in that batch, and it stops when 16 runs are already in flight unless `MAX_RUNNING_RUNS` says otherwise. A case that already has a run in progress shows a different message. |
| `/api/live` does not answer | The API process is down. A database that is still starting does not fail this check, and neither does a stopped worker. |
| `/api/ready` is unavailable | The process is up and waiting on the database, or the case schema is not there yet. It becomes ok after migrations can read `incidents`. |
| `/api/health` says the worker is down | Each worker writes its own heartbeat every 5 seconds, named from its host and process id. Health is `worker: down` when every beat is missing or older than 20 seconds. `workers` is how many beats are still fresh. A stale row does not count. One process stopping deletes only its row, so another worker that is still beating stays `ok` and the count drops by one. When the database cannot be read, that count is left out. The API process can still be live and ready. Check `docker compose logs worker`. |
| `/api/metrics` | Counts waiting runs, running runs, runs that finished in the last hour, and fresh worker heartbeats. It also says how many seconds the oldest waiting run has been queued. It does not include a case title, a note, or a host name. It stays unavailable until the database can be read, so a down database does not look like an empty queue. |
| `/metrics` | The same counts as Prometheus text, including `case_file_workers`. Point the scraper the company already runs at this path on the API, or at the console host, which forwards it. The API does not push the counts. An empty queue leaves out the oldest-wait line. Zero workers stays in the text. The text includes no case title, note, or host name, and it stays unavailable until the database can be read. |
| Need the log for one investigation | Copy the run id from the case. Worker lines for that run end with `case=<id> run=<id>`. |
| One source never answers | That source is recorded as not checked after `CONNECTOR_TIMEOUT_SECONDS` (15 unless the environment says otherwise). The other sources are still written into the note. A query that times out or fails is named on the timeline, and the queries from that source that did finish are still kept. The worker log contains `search timed out`. |
| A failed run shows `[redacted]` | The stored error and the worker line `investigation failed` replace tokens and configured secrets. The rest of the message stays. |

Worker logs:

```powershell
docker compose logs worker --tail 50
```

A healthy local worker contains `worker ready provider=ollama`. That line has no case. It ends with `tracing=off` until `OTEL_EXPORTER_OTLP_ENDPOINT` is an http collector, and then `tracing=otlp`. A run writes `investigation started`, `search finished`, then `investigation completed` or `investigation failed`. Each of those ends with `case=<id> run=<id>`. A stopped worker writes `investigation released` with the same pair. Search the log for the run id.

Set `OTEL_EXPORTER_OTLP_ENDPOINT` to an HTTP collector and the worker exports one span per investigation. Each tool call and each model turn is a child span. The span names the case id, the run id, the tool, and the status. It does not include the query, the note, or a secret. Leave the variable empty and the worker still runs; the spans are not exported. The same variable on the command line exports a span for that investigation. The collector is not started by this compose file.

A finished run stores the input and output tokens when the model reports them. Set `MODEL_INPUT_PER_MILLION` and `MODEL_OUTPUT_PER_MILLION` to the dollar price of one million tokens, and the run also stores that cost. Leave both at zero and the token counts are still stored, with no cost. A model that reports no tokens leaves both empty. The case sheet shows the counts, and the cost when it was priced.

A Datadog, Loki, or GitHub call that is rate limited waits once, at most 2 seconds, and tries again. If it is still limited, the case says that source was rate limited. The response body is not stored.

The worker refuses a tool that skips ahead. The order is latency and the error rate, then the logs, then commits and Kubernetes events, then the pull request, then the diff. A pull request is read by commit sha. The tool does not open or change one. A source that is not enabled is skipped. A refused step does not count as a search.

Local compose also reads `examples/metrics`. The checkout file repeats the `latency_ms` values already on the sample log. The case stores last and peak from those points. A service with no file is told there is no local metric. That is not stored as zero. The error-rate call is separate. The checkout file has no `error_rate` series, so the case says the rate was not read. It does not invent one.

## Command line, without the console

This path does not write to Postgres. It runs the same search and the same note as the worker, and it writes the kept lines to `.case/case.json`.

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements-dev.txt
pip install --no-deps -e .
copy .env.example .env
```

`requirements-dev.txt` pins the libraries. The API image installs `requirements.txt`, the same list without the test libraries.

Set `MODEL_PROVIDER=ollama` in `.env`, then:

```powershell
investigate --brief examples/sample-incident.md
```

## Tests

```powershell
pytest
```

The tests cover settings, the case file, log search, the API, and the worker's save path. They do not call Ollama.

## Deploy for a company

How to turn on the systems this company already runs, including a search API or one module of your own, is in [connecting](connecting.md). The worker only reads those systems.

Use the same API image and web image. Do not copy `docker-compose.yml` onto that host. The compose file binds Postgres to localhost and mounts the Docker socket for Floci. Production sets `DATABASE_URL` from a secret.

Set at least:

```text
DATABASE_URL=postgresql+psycopg://USER:PASSWORD@HOST:5432/investigations
MODEL_PROVIDER=bedrock
BEDROCK_MODEL_ID=global.anthropic.claude-sonnet-4-6
AWS_REGION=us-west-2
APP_ENV=prod
LOG_DIR=/var/case-file/logs
CLOUDWATCH_LOG_GROUP_PREFIX=/aws/ecs/
DATADOG_SITE=datadoghq.com
DATADOG_API_KEY=replace-me
DATADOG_APP_KEY=replace-me
LOKI_URL=https://loki.example.com
LOKI_TOKEN=replace-me
GITHUB_API_URL=https://api.github.com
GITHUB_TOKEN=replace-me
GITHUB_ORG=replace-me
AUTH_MODE=oidc
OIDC_ISSUER=https://login.example.com
OIDC_AUDIENCE=case-file
OIDC_CLIENT_ID=case-file
```

`AUTH_MODE=dev` and `DEV_AUTH_SECRET` are for the laptop compose file only. Production leaves them unset. The identity provider must issue a signed JWT access token whose `aud` is `OIDC_AUDIENCE`. A `services` claim lists the service names that person may open. A `roles` claim of `incident-admin` may open every service.

`APP_ENV=local` searches `LOG_DIR/<service>`. Those files have no time index. `APP_ENV=prod` searches CloudWatch, Datadog, Loki, and GitHub with the values above. Each of those searches covers its lookback ending now when the case started inside that span. A case that started earlier is searched from its start, for the same length. A search that finishes stores one timeline line naming that span. A source that was not checked does not get the line. Local logs do not. A log search that finishes also stores one timeline line naming the words it queried. A query that did not finish is left off. A query that finished with no lines stores one timeline line naming those words. A query that timed out or failed stores one timeline line naming those words. A query that returned a line, or that finished with no lines, is left off that line. A source that was not checked does not get it. A query that returned a line also stores one timeline line naming how many lines came back. Queries with the same count that sit together share a clause. A query that returned no lines, or that timed out or failed, is left off that line. When the count is 20, the line says that is the most this search keeps. GitHub and the Datadog metric do not get these lines. Local logs and MCP do. A command-line brief with no `Started` line keeps the span ending now. Set `CONNECTORS` to a shorter list when the company does not use every system, for example `CONNECTORS=cloudwatch,github`. Add `mcp` to that list to call one read-only tool on an MCP server. `MCP_TOOLS` is `service=tool` pairs, so a checkout case calls only its own tool. A tool whose name is a write, or names another service, is not called. A case for `checkout-api` reads log group `CLOUDWATCH_LOG_GROUP_PREFIX` + `checkout-api`, Datadog tag `service:checkout-api`, Loki label `{service="checkout-api"}`, and GitHub repository `GITHUB_ORG/checkout-api`. `DATADOG_METRIC` is optional. `SERVICE` in that query is the case service, and the query has to name that service. The metric uses the same span as the logs. The case stores last and peak. Leave it unset and the run says the metric was not queried. Override one service with `CLOUDWATCH_LOG_GROUPS` or `GITHUB_REPOS` (`checkout-api=acme/checkout`). The worker role needs `logs:FilterLogEvents` for CloudWatch. Do not put AWS keys in the environment file when the task role already has them.

Give the worker AWS credentials with permission to invoke that Bedrock model. Enable the model in the Bedrock console. The API container listens while `alembic upgrade head` retries. `/api/live` stays 200. `/api/ready` stays 503 until `incidents` can be read. The worker waits until `investigation_runs` and `worker_beats` can be selected. Run one or more worker processes. Each writes a heartbeat under its host and process id, and a stop deletes only that row. Put the web container behind HTTPS. Proxy `/api` and `/metrics` to the API the way `deploy/nginx.conf` does. `/metrics` is the queue counts and the fresh-worker count as Prometheus text. The API does not push them.

To keep a local model in production, leave `MODEL_PROVIDER=ollama` and point `OLLAMA_HOST` at an Ollama server the worker can reach. That is a valid company choice. Bedrock is the supported cloud model, not a requirement of the case record.

## What each control does

| Control | Calls the model? | Effect |
| --- | --- | --- |
| Sign in | No | Stores a bearer token for later requests |
| Use the checkout sample | No | Fills the form in the browser |
| Open case | No | Creates the case and stores the engineer's name |
| Add a note | No | Stores a fact on the case |
| Investigate | Yes, on the worker | Queues a run. The agent searches with read-only tools, can search again, and writes the note. Tokens in that note are replaced. A note that says this run changed the service keeps the other lines and records that it did not |
| Mark mitigated | No | Records who stopped the immediate harm |
| Mark resolved | No | Records who closed the case and blocks another investigation |

Above the case list, **All**, **Open**, **Investigating**, **Mitigated**, and **Resolved** filter that list. The choice stays in the page address. The list shows 50 cases. **Older cases** loads the next 50. The counts on the filters are the whole list, not just the page on screen.

## Stop the local stack

```powershell
docker compose down
```

`docker compose down -v` also deletes the local database volume.
