# Connect Case file

Case file does not replace the systems a company already runs. It reads them, then writes the note in its own database. Turn on the systems this company has. Leave the rest off.

The console does not change when the list changes. The investigation agent can call only the searches in that list, and only for the services on the case.

## Choose the list

`APP_ENV=prod` searches CloudWatch, Datadog, Loki, and GitHub. Set `CONNECTORS` to replace that list.

```text
CONNECTORS=cloudwatch,github
```

`APP_ENV=local` searches `LOG_DIR/<service>` unless `CONNECTORS` names something else. `mcp`, `http`, `traces`, `local_metrics`, and `kubernetes` stay off until the list names them. An unknown name fails at startup.

| You already have | Turn on | Settings |
| --- | --- | --- |
| CloudWatch Logs | `cloudwatch` | `CLOUDWATCH_LOG_GROUP_PREFIX` or `CLOUDWATCH_LOG_GROUPS`. The worker role needs `logs:FilterLogEvents`. A checkout case reads that prefix plus `checkout-api`. |
| Datadog | `datadog` | `DATADOG_API_KEY`, `DATADOG_APP_KEY`. `DATADOG_METRIC` is the latency query. `DATADOG_ERROR_METRIC` is the error-rate query. Both are optional. `SERVICE` in a query is this case's service, and the query has to name it. An empty query is stored as not queried. |
| Grafana Loki | `loki` | `LOKI_URL`, `LOKI_TOKEN`. The label is `{service="checkout-api"}`. |
| GitHub | `github` | `GITHUB_TOKEN`, and `GITHUB_ORG` or `GITHUB_REPOS`. The call lists commits, reads the pull request for one commit sha, and reads a capped diff. It does not open or change a pull request. When the token is empty and `APP_ENV=local`, the call reads `CHANGE_DIR/<service>`. |
| Traces | `traces` | `TRACE_URL` is a Jaeger query base. The worker GETs `/api/traces/<id>` and does not follow a redirect. `TRACE_TOKEN` when the server requires one. When `TRACE_URL` is empty and `APP_ENV=local`, the call reads `TRACE_DIR/<service>/<trace id>.txt`. A checkout case cannot read the payments directory. Pass a trace id, or a log line that contains `trace=<id>`. The result names the span that line joins. |
| Log files | `local_logs` | `LOG_DIR/<service>`. A checkout case cannot read the payments directory. |
| Local metrics | `local_metrics` | `METRIC_DIR/<service>/metric.txt`. Each line is a timestamp, a name, and a number. Latency and `error_rate` are separate calls. Last and peak are computed from those points. A missing series is not stored as zero. The checkout sample repeats the `latency_ms` values already on the sample log and has no error rate. A checkout case cannot read the payments file. |
| Kubernetes | `kubernetes` | `KUBERNETES_URL` is the API base. The worker GETs events and pods in that service's namespace and does not follow a redirect. `KUBERNETES_TOKEN` when the cluster requires one. `KUBERNETES_NAMESPACES` maps a service to a namespace; otherwise the namespace is the service name. The call returns event reason and message, and pod name, phase, and restart count. It does not return env, and it does not restart, scale, or delete. When `KUBERNETES_URL` is empty and `APP_ENV=local`, the call reads `K8S_DIR/<service>/events.txt`. The payments sample repeats the `1.42.0` deploy line already on the sample log. A checkout case cannot read the payments file. |
| An MCP tool server | `mcp` | `MCP_URL`, `MCP_TOOLS=checkout-api=search_checkout`. `MCP_TOKEN` when the server requires one. |
| A search API | `http` | `HTTP_URL`, `HTTP_TOKEN`, `HTTP_QUERY`. See below. |

`SERVICE_DEPENDENCIES` is optional company config. Use `owner=dependency` pairs, and `|` for more than one dependency on the same owner:

```text
SERVICE_DEPENDENCIES=checkout-api=payments-api|catalog-api,payments-api=vault
```

Those edges are not inferred from service names. The case still has to name a related service before the agent can search it. `/api/auth/me` returns only the edges the caller may open.

PagerDuty intake is separate from `CONNECTORS`. Set `PAGERDUTY_INTAKE_SECRET`, `PAGERDUTY_SERVICES=PDCHECKOUT=checkout-api`, and `PAGERDUTY_SEVERITY` when the body has no `sev1`–`sev4`. `POST /api/intake/pagerduty` opens a case. It does not start a run and does not call PagerDuty.

Slack intake is the same shape. Set `SLACK_INTAKE_SECRET`, `SLACK_CHANNELS=CCHECKOUT=checkout-api`, and `SLACK_SEVERITY` when the body has no `sev1`–`sev4`. `POST /api/intake/slack` opens a case. It does not start a run and does not post to Slack.

The model is a separate plug: `MODEL_PROVIDER=ollama`, `bedrock`, `openrouter`, or `openai`. OpenAI needs `OPENAI_API_KEY`. Production login is `AUTH_MODE=oidc`. `AUTH_MODE=dev` is refused when `APP_ENV=prod`.

## A search API you already have

`http` is for one endpoint you control, or a small proxy in front of a product whose own API is different. The worker POSTs JSON and reads plain text, one hit per line.

```text
CONNECTORS=github,http
HTTP_URL=https://logs.example.com/search
HTTP_TOKEN=replace-me
HTTP_QUERY=service:{service} {query}
HTTP_NAME=Splunk
```

The body is `service`, `query`, `q`, and `limit`. `q` is `HTTP_QUERY` with `{service}` and `{query}` filled in. Both placeholders are required. The rendered query has to contain the case service, so a checkout case cannot search payments.

```http
POST /search
Authorization: Bearer <HTTP_TOKEN>
Content-Type: application/json

{"service":"checkout-api","query":"timeout","q":"service:checkout-api timeout","limit":20}
```

Return plain text. An empty body is recorded as no lines. This search has no lookback of its own. The endpoint decides the window, and the case does not claim a span it did not set. `HTTP_NAME` is the word on the timeline, such as `Splunk`.

A second product that does not speak this JSON needs the module below, or an MCP server that already wraps it.

## A system this product does not ship

Put a module in the image you deploy. Point `CONNECTOR_MODULE` at it, and name it in `CONNECTORS`.

```python
from incident_investigation_agent.infrastructure.connectors.catalog import Connector, Search

def search(settings, service, query, limit, started_at):
    return f"{service}: ERROR {query}"

CONNECTOR = Connector(
    name="splunk",
    title="Splunk",
    searches=(
        Search(
            label="search_splunk",
            kind="log",
            failure="Splunk search failed",
            call=search,
        ),
    ),
)
```

```text
CONNECTOR_MODULE=company.splunk
CONNECTORS=splunk,github
```

`search` returns text. `kind` is `log`, `change`, or `symptom`. The label is one word. The call is read-only: it must not commit, push, restart, or roll back. Gather stores the text. It does not give the module a way to write the case except by that text.

`started_at` is the case start when the search wants a window. Local logs, MCP, and HTTP ignore it.

## Security

The worker searches and records. It cannot commit, push, restart, or roll back. A person marks the case mitigated or resolved.

- Secrets stay in the environment or the platform secret store. They are not written on the case. A failed run and a quoted line replace configured tokens, a bearer token, a GitHub token, an AWS access key, and a password in a URL with `[redacted]`.
- `HTTP_TOKEN` and `MCP_TOKEN` are request headers. Put neither in the URL. A URL with a user and password is refused.
- `HTTP_URL` is `https`, except `http://127.0.0.1` or `http://localhost` when `APP_ENV` is not `prod`. A redirect is not followed, so the token is not sent to a second host.
- `HTTP_QUERY`, a Datadog metric, and an MCP tool have to name this case's service. A checkout case does not call a payments tool or read a payments metric.
- MCP calls one tool from `MCP_TOOLS` for this service. A tool whose name means commit, push, restart, roll back, delete, or another write is not called.
- A missing setting fails that source and says which variable to set. The other sources are kept. A call still running after `CONNECTOR_TIMEOUT_SECONDS` (15) is that same failure.
- No token is 401. A service outside the grant is 403. Another service's case is 404.
- `CONNECTOR_MODULE` is code in your image, chosen by the operator. It is not a URL and not a field on the case. It runs inside the worker, so review it as you would review the worker.
- Each company runs its own database. Do not add a tenant column. Do not send incidents to a vendor as the way to use this product.
