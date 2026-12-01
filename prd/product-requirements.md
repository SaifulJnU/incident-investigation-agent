# Product requirements

Product: Case file  
Repository: incident-investigation-agent  
Status: working local slice, with a pluggable target  
Audience: the team building it, and a company that wants to run it

## 1. Problem

When production breaks, an on-call engineer reconstructs what happened from logs, deploys, metrics, and chat. That work is the same shape in every company. The tools are not. One team uses CloudWatch, another Datadog, another a folder of log files and GitHub.

Case file is an investigation record plus an agent. The record is the same for every company. The agent reaches the company's own systems through tools the company plugs in. The model that reasons over those tools is also a plug: a local Ollama model while developing, Amazon Bedrock when the company runs it in production.

## 2. Product intent

Any company can run one Case file deployment for its own incidents.

- The case (timeline, evidence, hypotheses, note, status) does not change between companies.
- Tools are plugins. A company enables the systems it actually has.
- The model is a plugin. Local and production can differ.
- The agent is read-only toward the company's systems. A person marks mitigation and resolution. Writes and remediation stay behind a later approval gate.
- A company does not have to send incidents to a vendor. The stack runs on their machine or in their cloud.

## 3. Users

| Person | What they do in the product |
| --- | --- |
| On-call engineer | Opens a case, adds what they already know, clicks Investigate, reads the note, marks mitigated or resolved |
| Incident lead | Reads the same case during the bridge and corrects the record |
| Platform owner | Installs the stack, chooses the model, and enables tool plugins for that company |
| Auditor | Reads each status change: who moved the case, from which status, and when. The case also stores the latest opener, mitigator, and resolver |

## 4. What exists today

This is the slice that runs.

- Web console at port 8080: sign in, open a case, list cases, add a note, investigate, mark mitigated, mark resolved.
- Sign-in. Production checks an OIDC access token. Local compose uses two development accounts.
- A person may open and read cases only for services on their token. `incident-admin` may open every service.
- API and a worker. Investigate returns immediately. The worker searches, then one model call writes the note.
- Postgres stores cases, evidence, and investigation runs, including who opened the case and who requested the run.
- The worker searches the connectors selected by `APP_ENV` and `CONNECTORS`. It stores each matching line itself. The model does not call tools.
- `APP_ENV=local` searches `LOG_DIR/<service>`. In Docker the checkout sample is `examples/logs/checkout-api`.
- `APP_ENV=prod` searches CloudWatch, Datadog, Loki, and GitHub. `CONNECTORS` can name a shorter list. `mcp` and `http` are included only when that list names them. `CONNECTOR_MODULE` adds one read-only connector from the company image. Connecting a system, and the security limits, are in [connecting](connecting.md).
- Model plug with two options: Ollama (local compose) and Amazon Bedrock (when `MODEL_PROVIDER=bedrock` and AWS credentials exist).
- CLI that investigates a prompt and writes `.case/case.json`, separate from the console database.

## 5. What a company will plug in

Built for logs, one Datadog metric, and GitHub commits. Slack and PagerDuty intake are still later. The contract below is what each plugin does.

A tool plugin:

- Has a name a company can enable or disable (`local_logs`, `cloudwatch`, `datadog`, `loki`, `github`, `mcp`).
- Exposes a search function the worker calls. A Strands tool wrapper may sit on that same function. Investigate does not ask the model to call it.
- Is read-only in the first version of that plugin.
- Returns text the note can quote. It does not write back to the external system.
- Declares the settings it needs (region, API key, log group) and fails with a clear message when those settings are missing.
- Can be omitted. A company with only GitHub and local files does not configure Datadog.

A model plugin:

- Is selected with `MODEL_PROVIDER`.
- Today: `ollama`, `bedrock`.
- Later, the same agent code can take any other provider Strands already supports, behind the same setting.
- The rest of the product does not mention the provider.

Intake plugins, later: a person can open a case by hand today. Slack and PagerDuty would open the same kind of case from an alert. They are not required to use the product.

## 6. Functional requirements

### 6.1 Case

- A person must present a bearer token. Without one, case routes return 401.
- A person can open a case with a title, service, severity (`sev1` to `sev4`), start time, and a description of what happened, when that service is in their grant. They may also name up to `MAX_RELATED_SERVICES` related services (4 unless the environment says otherwise). Each related name must be on the token. The owner name is the case service.
- Opening a case for another service returns 403. Reading another service's case returns 404.
- A case has a status: open, investigating, mitigated, resolved.
- The case list returns at most 50 cases, newest start time first. When more exist, the response names the start time and id of the last case. The next request passes those as `before` and `before_id`. Counts on the filters still cover every case in the grant.
- Only a person moves a case to mitigated or resolved.
- Investigate is refused when a run is already queued or running, and when the case is resolved.
- Investigate is refused with 429 when that service already has `MAX_QUEUED_RUNS` queued runs (128 unless the environment says otherwise). It is also refused with 429 when the company already has `MAX_QUEUED_COMPANY` queued runs (1000 unless the environment says otherwise). Another service can still queue until the company cap. A running or finished run does not count. The worker claims up to `WORKER_BATCH` waiting runs (4 unless the environment says otherwise) and stops when `MAX_RUNNING_RUNS` runs are already in flight (16 unless the environment says otherwise). Each waiting service gets a slot in that batch before a second run from a service already claimed. The claimed row stores the worker name. A running row whose worker heartbeat is missing or stale is failed on the next loop.

### 6.2 Investigation

- Investigate stores a run and returns without waiting for the model. On Postgres it notifies listening workers. Each service's waiting list holds at most `MAX_QUEUED_RUNS` runs, and the company holds at most `MAX_QUEUED_COMPANY`.
- The worker sends the model the title, service, severity, start time, description, and evidence already on the case. When the case names related services, the matching lines are grouped by service.
- Before that call, the worker searches every enabled connector on the owning service for `timeout`, `timed out`, and `500`, then at most two versions, two status codes, and three other words from the brief. It then searches once more for one status code, version, or word from the log message or the commit subject. Each related service is searched for `timeout`, `timed out`, and `500`, plus a version or status code from the brief. It does not get the extra words or a follow-up. Stored lines from a multi-service run are prefixed with the service. A run keeps at most `MAX_CONNECTOR_CALLS` connector calls (48 unless the environment says otherwise). Anything past that cap is recorded as not searched. The connector name, the log group, and the repository are not searched again. GitHub is asked for recent commits once, not again for that follow-up. When `DATADOG_METRIC` is set, Datadog is also asked once for that metric, not again for the follow-up.
- CloudWatch, Datadog, and Loki use their lookback ending now when the case started inside that span. A case that started earlier is searched from its start time, for that same length. GitHub uses its hour lookback the same way. Local log files have no time index. A command-line brief with no `Started` line keeps the span ending now.
- A CloudWatch, Datadog, Loki, or GitHub search that finishes stores one timeline line naming that span. Datadog's logs and its metric share the line. A source that was not checked does not get one. Local logs and MCP do not. The note is told the same sentence.
- A log search that finishes stores one timeline line naming the words it queried. The follow-up is the last clause when that call finished. A query that timed out or failed is left off. GitHub and the Datadog metric do not get this line. Local logs and MCP do. The note is told the same sentence.
- A log search that finishes with no lines stores one timeline line naming those queries. A query that returned a line, or that timed out or failed, is left off. GitHub and the Datadog metric do not get this line. The note is told the same sentence and is not told the internal miss name.
- A log search that times out or fails stores one timeline line naming those queries. It reads "CloudWatch did not finish 500, then 503." when the follow-up did not finish either. A query that returned a line, or that finished with no lines, is left off. A source that was not checked does not get this line. GitHub and the Datadog metric do not. The note is told the same sentence, and it is still told the error. The follow-up search does not read it.
- A log search that returns a line stores one timeline line naming how many lines came back. It reads "CloudWatch returned 1 line for timeout and 500, then 20 lines for 503, which is the most this search keeps." Queries with the same count that sit together share a clause. A query that returned no lines, or that timed out or failed, is left off. Twenty is the most one search is asked to return. GitHub and the Datadog metric do not get this line. The note is told the same sentence and is told to quote that count for that query. The follow-up search does not read it.
- The worker stores each matching line as evidence, at most 2000 characters. The model does not choose the searches and does not call tools.
- `DATADOG_METRIC` is one Datadog query. `SERVICE` in it is the case service. The query has to name that service, so a checkout case cannot read a payments metric. The call uses the same span as the Datadog logs. The case stores last and peak. When the setting is empty, the run says the metric was not queried.
- The worker stores the model's final text as the incident note. Tokens and configured secrets are replaced first. A line that is a tool call is dropped. A note that says this run restarted, rolled back, deployed, committed, or pushed keeps the other lines and records that the run did not change the service.
- The console shows the latest run: provider, model name, status, note, and error if the run failed.

### 6.3 Evidence

- A person can add a note of kind symptom, log, timeline, change, or hypothesis.
- The worker adds the same kinds for each matching line it keeps. A log line is `log`. A GitHub commit is `change`. A Datadog metric is `symptom`. A finished CloudWatch, Datadog, Loki, or GitHub search also stores one timeline line that names the span. A finished log search stores one timeline line that names the words it queried, another naming how many lines came back, another naming the queries that returned no lines, and another naming the queries that timed out or failed. A source that was not checked does not get that last line. GitHub and the Datadog metric do not. A matching line is stored at most 2000 characters. A longer line keeps its start and ends with `...`. A note a person writes is not cut by that limit.
- The console groups them: timeline (symptom, timeline, change), hypotheses, log lines.

### 6.4 Tools that must be pluggable

| Plugin | First capability | Status |
| --- | --- | --- |
| Local logs | Search text files in a configured directory | Built |
| Case file | Record and list evidence on the case | Built |
| CloudWatch Logs | Search a log group by time and filter | Built. `APP_ENV=prod` |
| Datadog | Search logs, and one metric for the case service | Built. `APP_ENV=prod` |
| Grafana or Loki | Search logs for the service label | Built. `APP_ENV=prod` |
| GitHub | List commits for the service in the lookback window | Built. `APP_ENV=prod` |
| HTTP search | POST each query to an https endpoint the company already runs | Built. Off until `CONNECTORS` includes `http` |
| Company module | One read-only `Connector` in the image, named by `CONNECTOR_MODULE` | Built. Off until `CONNECTORS` names it |
| Slack | Post nothing in v1. Later, open a case from a channel | Planned |
| PagerDuty | Open a case from an incident | Planned |

### 6.5 Models

| Provider | When a company uses it | Status |
| --- | --- | --- |
| Ollama | Local install. Any pulled model. `llama3.1` is the default local model | Built |
| Amazon Bedrock | Production, with the company's AWS credentials and an enabled model | Built, not used by local compose |
| Other Strands providers | A company that standardizes on another API | Planned as another `MODEL_PROVIDER` value |

## 7. Non-functional requirements

- A company keeps case data in its own Postgres. There is no shared multi-tenant service in this repository.
- Secrets (Datadog keys, GitHub tokens, AWS keys) come from the environment or the platform's secret store. They are not written into the case.
- Local Docker must not inherit a host `MODEL_PROVIDER=bedrock` or `APP_ENV=prod` by accident. The compose file sets Ollama and `APP_ENV=local`.
- The compose file is the laptop stack. Its published ports bind to 127.0.0.1. The password `investigator` and the Docker socket mounted for Floci stay on that machine. Production replaces `DATABASE_URL` and does not use this file.
- An investigation that cannot authenticate to a plugin fails that run with the underlying error. It does not invent a cause.
- `/api/live` returns 200 when the API process is up. It does not check the database. `/api/ready` returns 503 until the case schema can be read. A process waiting on the database is not the same as a process that is down. `/api/health` reports the database, and the worker as up when any heartbeat is fresh. The same response says how many heartbeats are fresh. A stale row does not count. When the database cannot be read, that count is omitted.
- `/api/metrics` counts queued runs, running runs, and runs that finished in the last hour, plus how long the oldest queued run has been waiting, and how many worker heartbeats are fresh. It does not include a title, a note, evidence, or a host name. It returns 503 until the schema can be read, so a down database does not look like an empty queue.
- `/metrics` repeats those counts as Prometheus text. An empty queue omits the oldest-wait gauge. The worker gauge stays when the count is zero. The API does not push the counts. A company scrapes this path with the agent it already runs. It returns 503 until the schema can be read, and the text includes no case title, note, or host name.
- The console works in a current desktop browser and on a narrow laptop width.

## 8. Success for the next test pass

A tester can:

1. Open the console and create the sample checkout case without a cloud account.
2. Click Investigate and see a completed run that used Ollama, not Bedrock.
3. See a note that quotes a line present in `examples/logs/checkout-api/api.log` and absent from the title.
4. See that same line stored as evidence by the worker, without the model calling a tool.
5. Mark the case mitigated, then resolved, and see Investigate disabled.
6. Point the same stack at Bedrock by changing the provider and supplying AWS credentials, without changing the console.

## 9. Out of scope for the current build

- Automatic remediation, rollbacks, and pull requests.
- Multi-tenant SaaS hosting for many companies in one database.
- Replacing a company's paging tool.
- Training a model on a company's incidents.

## 10. Open decisions

- How a company maps a service name is configuration: `CLOUDWATCH_LOG_GROUP_PREFIX`, `CLOUDWATCH_LOG_GROUPS`, `DATADOG_SERVICE_TAG`, `DATADOG_METRIC`, `LOKI_LABEL`, `GITHUB_ORG`, and `GITHUB_REPOS`.
- How long a run may stay in `running` before the worker marks it failed.
