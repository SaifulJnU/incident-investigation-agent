# Production review

Date: 31 October 2026  
Scope: the code on `main`, the design notes in `prd/`, and a local run of the suite.

This is a working record for the next changes. It is not a launch checklist.

## Where it stands

Case file is a solid single-company pilot. One on-call team can run it, sign in, keep a case, and get a note from logs the company already has.

It is not yet a service a company should page on. The record, the queue, and the access checks are ahead of the investigation itself. The investigation is a fixed word search, one Datadog metric when that query is set, plus one model call. The design notes now describe that same path.

| Area | Grade | Why |
| --- | --- | --- |
| Case record | Strong | Status history, actors, evidence kept apart from the note, one active run per case |
| Access | Strong for one company | 401 without a token, 403 for a service outside the grant, 404 for another service's case, dev login refused when `APP_ENV=prod` |
| Queue | The run table, with a wake-up | `FOR UPDATE SKIP LOCKED`, 128 waiting runs per service, 1000 waiting for the company, 16 in flight, `NOTIFY investigation_queued`, a 15-second connector timeout, a 20-minute run timeout for a live worker |
| Investigation | The weak part | The console does not let the model search. A word list does. A case older than the lookback is searched from its start, for that same length. When Datadog is given one metric, that query uses the same span and the note can quote last and peak. A finished log search names the words it queried, names how many lines came back, names a query that returned no lines, and names a query that did not finish |
| Operate it | Thin, with a queue snapshot | Live, ready, and a worker heartbeat exist. `/api/health` says how many heartbeats are fresh. `/api/metrics` counts queued, running, and recently finished runs, and it includes no case text. `/metrics` repeats those counts, including the worker count, as Prometheus text for a scraper the company already runs. The API does not push them. A push runs pytest |
| Scale | One company, a quiet hour | A second worker can run. A busy hour of investigations will queue, then return 429 |

## What already holds

These are worth keeping. Later work should sit on them.

- The API returns before the model runs. The worker claims the run.
- A connector that does not finish is dropped for that source. The other sources are kept.
- A failed run stores the error with tokens and configured secrets replaced. The finished note is stored the same way, and a claim that this run changed the service is marked as a note only.
- A stopping worker releases only the runs it holds, and clears only its own heartbeat.
- Postgres is the queue. There is no second bus to operate.
- The agent cannot commit, push, restart, or roll back. A person marks mitigated or resolved.
- Each company is meant to run its own database. That choice is the right one.

## Mistakes and drift

### The console and the CLI now investigate the same way

Both call `investigate_text`. That function runs `gather`, stores every matching line, then asks `build_note_agent` for one reply with no tools. The requirements, the system design, and the command line describe that path. The tool-calling prompt is gone.

The first search is still that fixed list. The run then searches once more, using one word or code from the log message or the commit subject, and then writes the note.

### A timeout and a deploy write different errors

`release_stale_runs` stores "This run passed the time limit before it finished." `release_held_runs` stores "The worker stopped before this run finished." The log line still names the reason (`timeout` or `worker-stopped`). A case that sat for 20 minutes no longer reads like a case interrupted by a deploy.

### Each worker process has its own heartbeat

`worker_beats.name` is `<hostname>-<pid>`. A second process does not overwrite the first. A process that is stopping deletes only its row. Health stays up while any row is newer than 20 seconds, and goes down when the last fresh row is gone. The same response, and the scrape, say how many rows are still fresh. A stale row does not add to that count, and the count does not include the host name. A crash still leaves its row until that timestamp is stale.

### The case list is one page, and a finding is a short quote

`list_incidents` returns at most 50 cases, ordered by start time and then by id. The response names the last case when another page exists. The counts above the list are still the whole grant. A matching line stored as evidence is at most 2000 characters. A longer line keeps its start and ends with `...`. One investigation can still run about ten queries on each log system, twenty lines a query, across every enabled connector. Those lines are copied onto the case, each one cut at that limit.

### The queue cap is per service

`MAX_QUEUED_RUNS` counts waiting runs for the case's owning service. Checkout can fill its own 128. Payments can still queue until `MAX_QUEUED_COMPANY` (1000). A running or finished run does not count. A script clicking Investigate on one service cannot fill the company queue by itself. `MAX_RUNNING_RUNS` (16) is how many runs may execute at once, across workers.

### The compose file stays on the laptop

`docker-compose.yml` says it is the laptop stack. Postgres, the API, the console, Floci, and the checkout sample publish on 127.0.0.1 only. The password is still `investigator`, and Floci still mounts the Docker socket so it can stand in for CloudWatch. Those two facts are why the file is not a deploy. A company runs the same images with its own `DATABASE_URL`.

### The API listens while migrations retry

`deploy/api.Dockerfile` starts uvicorn and runs `alembic upgrade head` beside it. `/api/live` stays 200. `/api/ready` stays 503 until `incidents` can be read. The schema note and the user manual say the same thing. A 503 during startup means the schema cannot be read yet. The worker still waits until `investigation_runs` and `worker_beats` can be selected.

### The suite runs on a push

`.github/workflows/tests.yml` runs `pytest` on every push and pull request, on Python 3.12. `web/package-lock.json` pins the console install. `requirements.txt` pins the API image. `requirements-dev.txt` pins that same tree plus pytest, and the workflow installs from it.

### The case names the span that was searched

A finished CloudWatch, Datadog, Loki, or GitHub search stores one timeline line. It reads "CloudWatch searched the last 60 minutes." when the case started inside the lookback, and "CloudWatch searched 60 minutes from <start>." when the search moved to the case start. Datadog's logs and its metric share that one line. A source that was not checked does not get the line. Local logs and MCP have no time index, so they do not get one. The note is told the same sentence and is told to quote that span. The follow-up search does not read that sentence. A second run does not copy a span the case already has.

### The case names the words that were searched

A finished log search stores one timeline line. It reads "CloudWatch searched timeout, timed out, and 500, then 503." when the follow-up finished, and "CloudWatch searched timeout, timed out, and 500." when the follow-up did not. A query that timed out or failed is left off. GitHub lists commits, and the Datadog metric is one query, so neither gets this line. A source that was not checked does not get it. Local logs and MCP do. The note is told the same sentence and is told to quote those words. The follow-up search does not read that sentence. A second run does not copy a line the case already has.

### The case names a query that returned no lines

A log search that finishes with no lines stores one timeline line. It reads "CloudWatch returned no lines for timed out and 500, then 503." when the follow-up also came back empty, and leaves off a query that returned a line or did not finish. GitHub and the Datadog metric do not get this line. A source that was not checked does not. Local logs and MCP do. The note is told that sentence instead of the internal miss name, and is told to say no lines came back. The follow-up search does not read that sentence. A second run does not copy a line the case already has.

### The case names how many lines a query returned

A log search that returns a line stores one timeline line. It reads "CloudWatch returned 1 line for timeout and 500, then 20 lines for 503, which is the most this search keeps." Queries with the same count that sit together share a clause. A query that returned no lines, or that timed out or failed, is left off. Twenty is the most one search is asked to return, so a full count says the result stopped there. GitHub and the Datadog metric do not get this line. A source that was not checked does not. Local logs and MCP do. The note is told that sentence and is told to quote the count for that query, not to add the counts into a total. The follow-up search does not read that sentence. A second run does not copy a line the case already has.

### The case names a query that did not finish

A log search that times out or fails stores one timeline line. It reads "CloudWatch did not finish 500, then 503." when the follow-up did not finish either, and leaves off a query that returned a line or came back empty. A source that was not checked, because it is not configured, does not get this line. GitHub and the Datadog metric do not get it. Local logs and MCP do. The note is told that sentence, and it is still told the error under sources that were not checked. The follow-up search does not read that sentence. A second run does not copy a line the case already has.

### The search asks one follow-up question

`gather` searches `timeout`, `timed out`, and `500`, then at most two versions, two status codes, and three extra words from the brief. It then takes one status code, version, or word from the lines that came back, if that token was not already searched, and runs that query before the note is written. A code or a version is chosen before an ordinary word. That token is read from the log message or the commit subject. The connector name, the log group, and the repository are not searched again. GitHub is still asked once, not again for the follow-up. A metric line is not a source for that word.

### Datadog can quote one metric

`DATADOG_METRIC` is one query. `SERVICE` in it is replaced with the case service, and the query has to name that service. The call uses the same span as the log search. The case stores last and peak as a symptom. The follow-up word search does not call it again. When the setting is empty, the run says the metric was not queried and still keeps the logs. A checkout case cannot read a payments metric.

## How far it scales

Scale here means more incidents for one company, in that company's own Postgres. It does not mean many companies in one database. The design already refuses that, and it should stay refused.

| Load | What happens |
| --- | --- |
| A few investigations an hour | Fine. The queue, the skip lock, and one worker are enough |
| Several at once | One worker claims `WORKER_BATCH` runs (4) while the in-flight count is under `MAX_RUNNING_RUNS` (16). Each waiting service gets a slot in that batch before a second run from a service already claimed. Each run fans out searches on up to eight threads, and stops at `MAX_CONNECTOR_CALLS` (48). The model call is the slow part |
| A bad hour | Each service's waiting list holds 128 runs, and the company holds 1000, then Investigate returns 429. Running runs do not count. A dead worker's runs free their slots when its heartbeat is gone |
| A second worker process | Safe. Each process has its own heartbeat row and deletes only that row on stop. Health stays up while either row is fresh, and the count shows when one of them is gone. The claim lock was already safe |
| Large log volume | Postgres will not be the first limit. CloudWatch, Datadog, Loki, and GitHub will, because one case fires a handful of queries at each of them |
| Many companies | A separate deployment each. Do not add a tenant column to this schema |

The worker loop sleeps one second when the queue is empty. That is cheap. The expensive part is the fan-out plus one model call per run, with a 15-second cap on each connector call and a 20-minute cap on the run.

## Plugging into systems the company already runs

Gather reads one catalog. `CONNECTORS` turns names on. A company does not edit `gather` to add a system. `http` posts each query to an https endpoint the company already runs. `CONNECTOR_MODULE` adds one `Connector` from code in that company's image. The steps and the security limits are in `prd/connecting.md`.

An MCP server attached only to the note model would not run during a search. Gather calls the catalog. The MCP connector is one of those calls.

`mcp` is that connector. It stays off until `CONNECTORS` includes it. Gather calls `search_mcp`, which talks to `MCP_URL` and keeps the text. The limits are:

- Read-only tools only. A tool name that means commit, push, restart, or roll back is not called.
- `MCP_TOOLS` is the allowlist, written as `service=tool`. A tool that is not listed is not called.
- A checkout case calls only the tool mapped to checkout. A tool whose name reads another service, such as payments, is not called.
- The same 15-second timeout, and the same redaction before a failure or a quoted line is stored.
- Results come back as text the note can quote. They are not written back to the other system.

## Changes worth making, in order

Each one is small enough to review, and each one is visible to a person using the product or operating it.

1. Done. The console, the command line, and the design notes all say Investigate gathers with the fixed query list and then writes one note.
2. Done. A run that passed the time limit and a run released because the worker stopped store different errors on the case.
3. Done. Each worker process writes its own heartbeat row and deletes only that row on stop.
4. Done. The case list returns 50 cases at a time, and a stored finding keeps at most 2000 characters.
5. Done. The queue cap is counted per service, so one service cannot fill the waiting list for the company.
6. Done. A workflow runs `pytest` on a push, and `web/package-lock.json` pins the console install.
7. Done. A run searches once more, using one word or code from the first findings, and then writes the note.
8. Done. An MCP connector calls one allowlisted read-only tool for the case service. A checkout case cannot call a payments tool.
9. Done. `/api/metrics` reports how many runs are queued, running, completed, or failed in the last hour, and how long the oldest queued run has waited. A down database stays 503 instead of an empty queue.
10. Done. The compose file publishes on localhost only and says it is not a deploy. The Docker socket stays, because Floci needs it, and the file says so.
11. Done. The schema note and the user manual say the API listens while migrations retry, so a 503 during startup is the schema, not a dead process.
12. Done. Python dependencies are pinned. The workflow and the API image install from that lock, so a push does not float the libraries under the tests.
13. Done. `/metrics` repeats the queue counts as Prometheus text. A company scrapes that path with the agent it already runs. The API does not push those counts. A down database stays 503, and the text includes no case title or note. The console proxy forwards `/metrics` to the API.
14. Done. `/api/health` and `/metrics` say how many worker heartbeats are fresh. Health stays up while that count is at least one. A stale row does not count, and the text includes no host name. A down database stays 503 on the scrape and does not report zero workers.
15. Done. CloudWatch, Datadog, Loki, and GitHub search from the case start when that start is older than their lookback, and they keep that same length. A case that began inside the lookback still searches the span ending now. A late investigation reads the hour the errors began. Local log files have no time index. A command-line brief keeps the span ending now unless it has a `Started` line.
16. Done. When `DATADOG_METRIC` is set, a run queries that one metric for the case service over the same span as the logs. The line stored on the case is a symptom: last and peak. A query that does not name this service is not called. An unset metric is recorded as not checked, and the log search still runs. The follow-up word search does not query the metric again.
17. Done. The follow-up query is a status code, a version, or a word from the log message or the commit subject. It does not search the connector name, the log group, or the repository that this product wrote in front of that line.
18. Done. A finished CloudWatch, Datadog, Loki, or GitHub search stores one timeline line naming the span. A case that started inside the lookback reads "the last 60 minutes." A case that started earlier reads "60 minutes from <start>." Datadog's logs and its metric share that line. A source that was not checked does not get one. Local logs and MCP do not. The note is told the same sentence. The follow-up search does not read it.
19. Done. A finished log search stores one timeline line naming the words it queried. The line reads "CloudWatch searched timeout, timed out, and 500, then 503." when the follow-up finished, and leaves that clause off when it did not. A query that timed out or failed is not named. GitHub and the Datadog metric do not get this line. A source that was not checked does not. Local logs and MCP do. The note is told the same sentence. The follow-up search does not read it.
20. Done. A log search that finishes with no lines stores one timeline line naming those queries. It reads "CloudWatch returned no lines for timed out and 500, then 503." when the follow-up was empty too. A query that returned a line, or that timed out or failed, is left off. GitHub and the Datadog metric do not get this line. A source that was not checked does not. Local logs and MCP do. The note is told that sentence instead of the internal miss name. The follow-up search does not read it.
21. Done. A log search that times out or fails stores one timeline line naming those queries. It reads "CloudWatch did not finish 500, then 503." when the follow-up did not finish either. A query that returned a line, or that finished with no lines, is left off. A source that was not checked does not get this line. GitHub and the Datadog metric do not. Local logs and MCP do. The note is told that sentence, and it is still told the error. The follow-up search does not read it.
22. Done. A log search that returns a line stores one timeline line naming how many lines came back. It reads "CloudWatch returned 1 line for timeout and 500, then 20 lines for 503, which is the most this search keeps." Queries with the same count that sit together share a clause. A query that returned no lines, or that timed out or failed, is left off. Twenty is the most one search is asked to return. GitHub and the Datadog metric do not get this line. A source that was not checked does not. Local logs and MCP do. The note is told that sentence and is told to quote the count for that query. The follow-up search does not read it.
23. Done. A claim of several runs takes the oldest waiting run of each service before a second run from a service already in that batch. Four older checkout runs no longer fill the batch while payments is waiting. A service alone still fills the spare slots. The rows are still locked with `FOR UPDATE SKIP LOCKED`.
24. Done. The stored note has tokens and configured secrets replaced. A line that is a tool call is dropped. A note that says this run restarted, rolled back, deployed, committed, or pushed keeps the other lines and adds "This run did not change the service. It only stored this note." Advice to roll back stays as written. The model still has no tools, and there is no second model grading the note.
25. Done. The waiting list is 128 runs per owning service and 1000 for the company. Workers stay at `WORKER_BATCH` claims and stop at `MAX_RUNNING_RUNS`. A committed insert notifies `investigation_queued`. A claimed row stores `worker_name`, and a dead worker's runs are failed when that heartbeat is gone. A case may name up to four granted related services. Those get the symptom queries only, and a run stops at `MAX_CONNECTOR_CALLS`.

Leave Slack and PagerDuty intake until a case opened by hand is something an on-call engineer trusts. Intake onto a weak search just creates more cases.
