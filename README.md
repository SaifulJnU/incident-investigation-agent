# Case file

On-call engineers lose the first minutes of an incident to the same hunt: CloudWatch, Datadog, Loki, and GitHub, then a note written by hand. Case file does that hunt and leaves a record a person can act on.

The alert system still pages. This service writes the investigation. The numbers on the diagram are the order.

<img src="docs/system-design.jpg" alt="System design of Case file. An on-call engineer clicks Investigate. The API checks the token and either queues a run or returns 409. Postgres holds the case and the queue. A worker claims the run, plans searches from the brief, fans out across CloudWatch, Datadog, Loki, and GitHub, keeps the evidence, and a note model writes the incident note. The worker is read-only." width="1000">

## One investigation

1. An engineer opens a case for one owning service. They may also name up to four related services that their token grants. They click Investigate.
2. The API checks the token and the service grant. No token is 401. A service outside the grant, including a related service, is 403. Another service's case is 404.
3. A case that is resolved, or already has a run in progress, is refused with 409. A service that already has 128 waiting runs, unless `MAX_QUEUED_RUNS` says otherwise, is refused with 429. The whole company is refused with 429 at 1000 waiting runs, unless `MAX_QUEUED_COMPANY` says otherwise. Another service can still queue until that company cap.
4. A clear case is queued. The API returns 202 and notifies a listening worker. It does not call the model. A missed notification still leaves the row for the next poll.
5. A worker, outside that request, claims a batch with `FOR UPDATE SKIP LOCKED`. The batch size is `WORKER_BATCH` (4 unless the environment says otherwise). The batch takes the oldest waiting run of each owning service before a second run from a service already in that batch. It stops when `MAX_RUNNING_RUNS` runs are already in flight (16 unless the environment says otherwise). The claimed row stores that worker's name.
6. It builds a brief from the case and searches the systems this company has enabled. The owning service is searched for `timeout`, `timed out`, and `500`, plus a version, a status code, and a few words from the brief. Each related service is searched for those symptom queries and any version or status code in the brief, not the extra words, and not a second follow-up. A run stops at `MAX_CONNECTOR_CALLS` (48 unless the environment says otherwise) and records the rest as not searched. On the owning service it then searches once more for one word or code from the log message or the commit subject, not from the connector name, the log group, or the repository. CloudWatch, Datadog, Loki, and GitHub search the lookback ending now when the case started inside it, and from the case start for that same length when it started earlier. Each of those searches that finishes leaves one timeline line naming that span. A source that was not checked does not. Local logs do not, because those files have no time index. Each log search that finishes also leaves one timeline line naming the words it queried. A query that did not finish is left off that line. A query that finished with no lines leaves one timeline line naming those words. A query that timed out or failed leaves one timeline line naming those words. A query that returned a line, or that finished with no lines, is left off that line. A source that was not checked does not get it. A query that returned a line also leaves one timeline line naming how many lines came back. Queries with the same count that sit together share a clause. A query that returned no lines, or that timed out or failed, is left off that line. When the count is 20, the line says that is the most this search keeps. GitHub and the Datadog metric do not get these lines. When `DATADOG_METRIC` is set, Datadog is also asked once for that metric over the same span, and the case stores last and peak. A query that names another service is not called. The searches are read-only. The model does not choose them.
7. One model call writes the note. Tokens and configured secrets in that note are replaced before it is stored. A tool-call line is dropped. A note that says this run restarted, rolled back, deployed, committed, or pushed keeps the other lines and records that the run did not change the service. Evidence stays apart from that prose: symptom, log, timeline, change, hypothesis.
8. The console poll shows the note. A person marks the case mitigated or resolved.

The worker searches and records. It cannot commit, push, restart, or roll back.

## What you can measure

| Measure | What the product records |
| --- | --- |
| Time to a note | Each run moves from queued to running to completed or failed, with a start and a finish |
| Who acted | Each status change keeps the name and login. The case also stores the latest opener, mitigator, and resolver |
| Scope | One owning service per case. Up to four related services, each one on the token. A checkout case cannot read payments logs unless payments is named and granted |
| Outcome | Open, investigating, mitigated, or resolved, with counts on the case list |
| Evidence | Symptoms, log lines, timeline entries, changes, and hypotheses, kept apart from the prose note |

Severity is `sev1` through `sev4`. Paging stays in the existing alert tool.

## What the build shows

| Part | In this build |
| --- | --- |
| Search | 4 production systems (CloudWatch, Datadog, Loki, and GitHub), a local log folder, an HTTP search the company already runs, or one module of its own. Datadog can also read one metric named by `DATADOG_METRIC`. MCP and HTTP stay off until `CONNECTORS` includes them |
| Model | Amazon Bedrock in production, Ollama locally. The console does not change |
| Login | Company identity provider in production (OIDC, PKCE). The demo username and password start only when `APP_ENV=local`. Production refuses to start with `AUTH_MODE=dev` |
| Access | No token is 401. A service the token does not grant is 403. Another service's case is 404 |
| Work split | The API returns immediately. A worker asks the model and writes the note |
| Safety | The worker searches and records. It cannot commit, push, restart, or roll back |
| Trace | Worker lines for one run end with that case id and that run id |
| Search bound | A connector call that does not finish is failed for that source. The other sources are kept. The run does not stay in progress until the 20-minute timeout |
| Stored errors | A failed run keeps the error with tokens and configured secrets replaced. A connector failure that is not an HTTP response is stored the same way |
| Status history | Open, investigating, mitigated, and resolved are kept in order. A finished run records the return to open. A later edit does not erase the earlier one |
| Queue | Each service may have 128 waiting runs, and the company 1000, unless the environment says otherwise. A further Investigate returns 429. At most 16 runs are in flight. A running or finished run does not count toward the waiting caps |
| Probes | `/api/live` is 200 when the process is up. `/api/ready` is 503 while it waits on the database. `/api/health` reports the worker down only when every heartbeat is missing or stale, and it says how many heartbeats are fresh. `/api/metrics` counts the queue and the fresh workers, and it does not include case text. `/metrics` repeats those counts as Prometheus text |
| Case list | 50 cases a page, newest start first. Older cases loads the next page. A stored finding is at most 2000 characters |
| Case page | The incident note sits under the brief, with how long it took. Below that, one record lists status, evidence, and each note in time order |
| Tests | 158 automated tests for access, connectors, the API, the worker, and the command line |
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
