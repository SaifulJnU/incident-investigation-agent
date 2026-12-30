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
| Auditor | Reads each status change: who moved the case, from which status, and when. Tool steps show which searches ran. Markdown export includes both. The model transcript is not stored. The case also stores the latest opener, mitigator, and resolver |

## 4. What exists today

This is the slice that runs.

- Web console at port 8080: sign in, open a case, list cases, add a note, investigate, mark mitigated, mark resolved.
- Sign-in. Production checks an OIDC access token. Local compose uses two development accounts.
- A person may open and read cases only for services on their token. `incident-admin` may open every service.
- API and a worker. Investigate returns immediately. The worker runs the investigation agent, which searches with read-only tools and then writes the note.
- Postgres stores cases, evidence, and investigation runs, including who opened the case and who requested the run.
- The investigation agent calls the connectors selected by `APP_ENV` and `CONNECTORS`. It chooses the query, reads the result, and can search again. The worker stores each tool result. The tools are read-only.
- `APP_ENV=local` searches `LOG_DIR/<service>`. In Docker the checkout sample is `examples/logs/checkout-api`.
- `APP_ENV=prod` searches CloudWatch, Datadog, Loki, and GitHub. `CONNECTORS` can name a shorter list. `mcp`, `http`, `traces`, and `kubernetes` are included only when that list names them. `CONNECTOR_MODULE` adds one read-only connector from the company image. Connecting a system, and the security limits, are in [connecting](connecting.md).
- Model plug: Ollama (local compose), Amazon Bedrock (when `MODEL_PROVIDER=bedrock` and AWS credentials exist), OpenRouter on this laptop, and OpenAI when `MODEL_PROVIDER=openai` and `OPENAI_API_KEY` is set.
- CLI that investigates a prompt and writes `.case/case.json`, separate from the console database.

## 5. What a company will plug in

Built for logs, one Datadog metric, and GitHub commits. PagerDuty and Slack can open a case when intake is configured. Slack intake posts nothing. The contract below is what each plugin does.

A tool plugin:

- Has a name a company can enable or disable (`local_logs`, `cloudwatch`, `datadog`, `loki`, `github`, `mcp`).
- Exposes a search function the worker calls. A Strands tool wrapper may sit on that same function. Investigate does not ask the model to call it.
- Is read-only in the first version of that plugin.
- Returns text the note can quote. It does not write back to the external system.
- Declares the settings it needs (region, API key, log group) and fails with a clear message when those settings are missing.
- Can be omitted. A company with only GitHub and local files does not configure Datadog.

A model plugin:

- Is selected with `MODEL_PROVIDER`.
- Today: `ollama`, `bedrock`, `openrouter`, and `openai`.
- The same agent code takes those providers behind the same setting.
- The rest of the product does not mention the provider.

Intake: a person can open a case by hand. PagerDuty can open the same kind of case from an alert when `PAGERDUTY_INTAKE_SECRET` and `PAGERDUTY_SERVICES` are set. The webhook does not start a run and does not call PagerDuty. Slack can open a case from a mapped channel when `SLACK_INTAKE_SECRET` and `SLACK_CHANNELS` are set. That webhook does not start a run and does not post to Slack. Intake is not required to use the product.

## 6. Functional requirements

### 6.1 Case

- A person must present a bearer token. Without one, case routes return 401.
- A person can open a case with a title, service, severity (`sev1` to `sev4`), start time, and a description of what happened, when that service is in their grant. They may also name up to `MAX_RELATED_SERVICES` related services (4 unless the environment says otherwise). Each related name must be on the token. The owner name is the case service.
- `SERVICE_DEPENDENCIES` is a company-supplied map, such as `checkout-api=payments-api`. Names are never inferred from the service string. The console can suggest those dependencies when opening a case. A dependency is searchable only when it is named on the case.
- Opening a case for another service returns 403. Reading another service's case returns 404.
- A case has a status: open, investigating, mitigated, resolved.
- The case list returns at most 50 cases, newest start time first. When more exist, the response names the start time and id of the last case. The next request passes those as `before` and `before_id`. Counts on the filters still cover every case in the grant.
- Only a person moves a case to mitigated or resolved.
- Investigate is refused when a run is already queued or running, and when the case is resolved.
- Investigate is refused with 429 when that service already has `MAX_QUEUED_RUNS` queued runs (128 unless the environment says otherwise). It is also refused with 429 when the company already has `MAX_QUEUED_COMPANY` queued runs (1000 unless the environment says otherwise). Another service can still queue until the company cap. A running or finished run does not count. The worker claims up to `WORKER_BATCH` waiting runs (4 unless the environment says otherwise) and stops when `MAX_RUNNING_RUNS` runs are already in flight (16 unless the environment says otherwise). Each waiting service gets a slot in that batch before a second run from a service already claimed. The claimed row stores the worker name. A running row whose worker heartbeat is missing or stale is failed on the next loop.

### 6.2 Investigation

- Investigate stores a run and returns without waiting for the model. On Postgres it notifies listening workers. Each service's waiting list holds at most `MAX_QUEUED_RUNS` runs, and the company holds at most `MAX_QUEUED_COMPANY`.
- The worker sends the model the title, service, severity, start time, description, and evidence already on the case, plus the read-only search tools for the connectors this company has enabled.
- The model decides what to look at. Each enabled connector is a different question: logs from one system, recent changes, or a metric. It calls them in order: latency and the error rate, then every log source, then commits and Kubernetes events, then the pull request, then the diff. A pull request is read by commit sha and is not opened or changed. A tool refuses a later step until the earlier one has been called, and that refusal does not count as a search. A step that is not enabled is skipped. A trace waits until the logs have been read. It then reads the owning service and the related services named on the case. An empty result from one source does not settle the others. A service that is not on the case is refused. A run keeps at most `MAX_CONNECTOR_CALLS` connector calls (48 unless the environment says otherwise). The next call is told to write the note from the lines it already has. If the model writes a note before looking at a source, the worker asks it once to look.
- CloudWatch, Datadog, and Loki use their lookback ending now when the case started inside that span. A case that started earlier is searched from its start time, for that same length. GitHub uses its hour lookback the same way. Local log files have no time index. A command-line brief with no `Started` line keeps the span ending now.
- The worker stores each tool result as evidence, at most 2000 characters. When the case names more than one service, the stored line is prefixed with the service that was searched.
- `DATADOG_METRIC` is the latency query. `DATADOG_ERROR_METRIC` is the error-rate query. `SERVICE` in either query is the case service, and the query has to name that service, so a checkout case cannot read a payments metric. The call uses the same span as the Datadog logs. The case stores last and peak. When a setting is empty, the run says that query was not made. An error rate is not invented.
- `local_metrics` reads `METRIC_DIR/<service>/metric.txt`. Latency and the error rate are separate calls, and both run before the logs. Last and peak are computed from the points in that file. A missing file is not stored as zero. A file with no `error_rate` series says so, and the rate is not invented. The checkout sample repeats the `latency_ms` values already on the sample log and has no error rate. A checkout case cannot read the payments file. The connector stays off until `CONNECTORS` names it.
- The model's last step returns a report: impact, leading cause, evidence ids, alternative, confidence, next checks, and the safest mitigation. A leading cause with no evidence id is rejected. When that object is missing or rejected, the labeled lines are stored as the note. An empty note fails the run. Tokens and configured secrets are replaced first. A line that is a tool call is dropped. A note that says this run restarted, rolled back, deployed, committed, or pushed keeps the other lines and records that the run did not change the service. The words "root cause" are stored as "hypothesis".
- The worker also stores hypothesis rows for that run. The leading cause is one row. An alternative is another row. Each row has confidence `low`, `medium`, or `high`, status `hypothesis`, and the evidence ids that support it. High confidence requires evidence from two different sources. An alternative does not rise above medium. A cause that cites no evidence id on the case is stored as missing evidence and stays low. The console shows each hypothesis beside those evidence rows.
- GitHub can list commits, read the pull request for one commit sha, and read one commit's diff. The diff is capped. The tool does not open, merge, or change a pull request. With no token, a local run reads `examples/changes` instead, and production says GitHub is not configured. The worker stores a UTC timeline from timestamps in the tool results and one computed gap sentence. A note that states a different gap loses that line. The console shows the timeline and that sentence.
- When `NATS_URL` is set, Investigate writes an outbox row in the same transaction as the run and publishes it to JetStream. The worker acknowledges the message only when the run is completed or failed. A second delivery of a live run does not start another investigation. A delivery whose worker heartbeat is gone resumes that run and skips tool calls that already finished. When `NATS_URL` is empty, `NOTIFY` remains the wake-up. A full queue still returns 429 and publishes nothing. A second Investigate on an active case still returns 409.
- Each tool call is stored with its name, arguments, status, error, and evidence id. A connector failure is retried with backoff and jitter, then recorded. The other sources are still read. A suggested rollback is an approval row with status `waiting`. No route and no worker executes it. The case has three screens. Overview keeps the note, the hypotheses, the gap, and the export. Steps lists each tool call and updates while a run is going. Evidence lists the stored rows, can filter them, and shows the timeline. A step can open the evidence row it stored. Export is Markdown generated from the hypothesis and the timeline.
- The console shows the latest run: provider, model name, status, note, and error if the run failed.

### 6.3 Evidence

- A person can add a note of kind symptom, log, timeline, change, or hypothesis.
- The worker adds the same kinds for each matching line it keeps. A log line is `log`. A GitHub commit is `change`. A Datadog metric is `symptom`. A finished CloudWatch, Datadog, Loki, or GitHub search also stores one timeline line that names the span. A finished log search stores one timeline line that names the words it queried, another naming how many lines came back, another naming the queries that returned no lines, and another naming the queries that timed out or failed. A source that was not checked does not get that last line. GitHub and the Datadog metric do not. A matching line is stored at most 2000 characters. A longer line keeps its start and ends with `...`. A note a person writes is not cut by that limit.
- The console groups them: timeline (symptom, timeline, change), hypotheses, log lines.

### 6.4 Tools that must be pluggable

| Plugin | First capability | Status |
| --- | --- | --- |
| Local logs | Search text files in a configured directory | Built |
| Local metrics | Last and peak from one metric file for the case service | Built. Off until `CONNECTORS` includes `local_metrics` |
| Case file | Record and list evidence on the case | Built |
| CloudWatch Logs | Search a log group by time and filter | Built. `APP_ENV=prod` |
| Datadog | Search logs, and one metric for the case service | Built. `APP_ENV=prod` |
| Grafana or Loki | Search logs for the service label | Built. `APP_ENV=prod` |
| GitHub | List commits, read the pull request for one sha, and read a capped diff | Built. `APP_ENV=prod` |
| Traces | Read one trace id and join a log line to its span | Built. Off until `CONNECTORS` includes `traces` |
| Kubernetes | Read events and pod status for the case service | Built. Off until `CONNECTORS` includes `kubernetes`. Does not restart, scale, or delete |
| HTTP search | POST each query to an https endpoint the company already runs | Built. Off until `CONNECTORS` includes `http` |
| Company module | One read-only `Connector` in the image, named by `CONNECTOR_MODULE` | Built. Off until `CONNECTORS` names it |
| Slack | Open a case from a mapped channel. Post nothing | Built. Off until `SLACK_INTAKE_SECRET` is set. Does not start a run |
| PagerDuty | Open a case from an incident | Built. Off until `PAGERDUTY_INTAKE_SECRET` is set. Does not start a run |

### 6.5 Models

| Provider | When a company uses it | Status |
| --- | --- | --- |
| Ollama | Local install. Any pulled model. `llama3.1` is the default local model | Built |
| Amazon Bedrock | Production, with the company's AWS credentials and an enabled model | Built, not used by local compose |
| OpenAI | A company that already uses the OpenAI API | Built. `MODEL_PROVIDER=openai` needs `OPENAI_API_KEY` |

## 7. Non-functional requirements

- A company keeps case data in its own Postgres. There is no shared multi-tenant service in this repository.
- Secrets (Datadog keys, GitHub tokens, AWS keys) come from the environment or the platform's secret store. They are not written into the case.
- Local Docker must not inherit a host `MODEL_PROVIDER=bedrock` or `APP_ENV=prod` by accident. The compose file sets Ollama and `APP_ENV=local`.
- The compose file is the laptop stack. Its published ports bind to 127.0.0.1. The password `investigator` and the Docker socket mounted for Floci stay on that machine. Production replaces `DATABASE_URL` and does not use this file.
- An investigation that cannot authenticate to a plugin fails that run with the underlying error. It does not invent a cause.
- `/api/live` returns 200 when the API process is up. It does not check the database. `/api/ready` returns 503 until the case schema can be read. A process waiting on the database is not the same as a process that is down. `/api/health` reports the database, and the worker as up when any heartbeat is fresh. The same response says how many heartbeats are fresh. A stale row does not count. When the database cannot be read, that count is omitted.
- `/api/metrics` counts queued runs, running runs, and runs that finished in the last hour, plus how long the oldest queued run has been waiting, and how many worker heartbeats are fresh. It does not include a title, a note, evidence, or a host name. It returns 503 until the schema can be read, so a down database does not look like an empty queue.
- `/metrics` repeats those counts as Prometheus text. An empty queue omits the oldest-wait gauge. The worker gauge stays when the count is zero. The API does not push the counts. A company scrapes this path with the agent it already runs. It returns 503 until the schema can be read, and the text includes no case title, note, or host name.
- An investigation writes one OpenTelemetry span. Each tool call and each model turn is a child span. Attributes are the case id, the run id, the owning service, the tool name, and the status. The query, the note, and configured secrets are not attributes. Spans are exported when `OTEL_EXPORTER_OTLP_ENDPOINT` is an http or https URL. An empty value does not export, and the run still finishes.
- A finished run stores the input and output token counts when the provider reports them. The dollar cost is those counts times `MODEL_INPUT_PER_MILLION` and `MODEL_OUTPUT_PER_MILLION`. When both rates are zero, or the provider reports no tokens, the cost stays empty. The note is not used to invent a count.
- A Datadog, Loki, or GitHub call that returns a rate limit waits once, at most 2 seconds, and tries again. If the second call is still limited, the case stores that the source was rate limited. The response body is not stored.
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

- How a company maps a service name is configuration: `CLOUDWATCH_LOG_GROUP_PREFIX`, `CLOUDWATCH_LOG_GROUPS`, `DATADOG_SERVICE_TAG`, `DATADOG_METRIC`, `DATADOG_ERROR_METRIC`, `LOKI_LABEL`, `GITHUB_ORG`, and `GITHUB_REPOS`.
- How long a run may stay in `running` before the worker marks it failed.
