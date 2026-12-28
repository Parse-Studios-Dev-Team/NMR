# MCP tool calls in Langfuse

This is a map of what the NMR-V2 MCP server (`mcp-server/`) writes to Langfuse,
and how to read latency, errors, and callers. It does not call Langfuse.
Nothing here needs a key in the repo.

Langfuse turns each MCP tool call into one trace. The root observation is
type **tool** and is named `mcp:<tool>`, for example `mcp:list_transactions`.
Guard and HTTP work are child spans on that same trace. Langfuse's latency
percentiles (p50, p90, p95, p99) are computed from the observation's start
and end. This server does not calculate percentiles itself.

## What a tool span carries

Every value is operational. Payees, memos, amounts, balances, client dates,
account ids, household ids, and exact row counts are not on the span.

| Where it shows up | Example | Why it is safe |
| --- | --- | --- |
| Observation name | `mcp:list_transactions` | A catalog tool name. |
| Metadata `tool` | `list_transactions` | Same catalog name, so the UI can filter on it. |
| User id | `accountant` | Allowlisted bot label: `accountant`, `coordinator`, `backend`, or `mcp`. |
| Session id | `accountant-2026-11-18-7db1ea00` | That label, the process date, and a random suffix. One session per MCP process. |
| Trace tag | `accountant` | The same label, so tags group callers. |
| Metadata `agent` | `accountant` | The same label again, inside metadata. |
| Observation type | `tool` | Tells Langfuse this is a tool call, which is what latency views aggregate. |
| Level | `DEFAULT` or `ERROR` | `ok` maps to `DEFAULT`. `error` maps to `ERROR`. |
| Metadata `status` | `ok` or `error` | The tool result, not a sentence. |
| Metadata `duration_ms` | `38` | Whole milliseconds of the tool body, rounded. Not a percentile. |
| Metadata `error_class` | `ValueError` or `UnknownError` | An allowlisted exception class. The message is never stored. Anything else becomes `UnknownError`. |
| Status message | `ValueError` | The same class name, so the trace header is not the exception text. |
| Metadata `error_code` | `NOT_FOUND` | A structured tool code such as `NOT_FOUND` or `CONFIRM_REQUIRED`. Unknown codes become `REQUEST_FAILED`. |
| Metadata `route_template` | `/api/accounts/{account_id}/transactions` | A path template. Present on the tool span only when that call used one backend route. A filled-in URL is rewritten or dropped. |
| Resource `service.name` | `parse-studios-nmr-v2-mcp` | This process, not a user. |
| `service.version`, Langfuse version, and release | `abc1234def` or `unversioned` | `NMR_GIT_SHA` when it is 7–40 hex digits. Otherwise the literal `unversioned`. A raw release env value is not copied through. |

Counts on the span are bands: `0-5`, `6-10`, `11-25`, `26-50`, `51-100`,
`101-500`, `500+`. Zero through five share `0-5`, so a single row is not an
exact count. Dollar amounts appear only when they are already a range such
as `100-500`.

`NMR_TRACE_AGENT` may select the caller. If it is not one of the four labels
above, the span stays `accountant`. `bin/run-stdio` sets `accountant`.
`bin/run-stdio-coordinator` sets `coordinator`.

## See one call

1. Open the NMR-V2 project in Langfuse (local lab: `http://localhost:3300`).
2. Go to **Tracing**.
3. Filter the name to `mcp:` or the observation type to **tool**.
4. Open a row. The timeline shows the tool span and any child spans. The
   latency on that row is the span's own start-to-end time.
5. The trace header shows the user, the session, and the tag. Those three
   are the caller label. Metadata lists `tool`, `status`, `duration_ms`,
   and, when present, `error_class`, `error_code`, and `route_template`.

**Users** groups traces by user id. **Sessions** groups them by session id.
A filter on the tag `accountant` or `coordinator` is the same split, and tags can
be used in a metrics query (user id and session id are high cardinality, so
the metrics API would rather filter by them than group by them).

## Latency percentiles

Langfuse already stores each observation's latency in milliseconds. Dashboards
and the Metrics API aggregate that column. You do not add p50 or p95 to the
span.

In the UI, a dashboard widget on the **observations** view, measure
**latency**, aggregation **p95**, grouped by **name**, shows one p95 per
tool. The same widget with p50, p90, or p99 is the other percentiles. Filter
type to **tool** so guard and HTTP child spans stay out of the tool number.
`duration_ms` in metadata is the rounded tool-body time for a quick look.
Use the latency measure for percentiles, because that is the span clock
Langfuse aggregates.

## Error rate

Level `ERROR` means the tool status was `error`. Level `DEFAULT` means `ok`.
This server does not emit `WARNING`.

Group observations by **name** and **level** and count them. For one tool,
the error rate is the `ERROR` count divided by the `ERROR` plus `DEFAULT`
count. The class and the code say what failed. They never include the
exception text or the backend `detail`.

## Metrics API example

The current query API is `GET /api/public/v2/metrics`. Replace the two
timestamps. Basic auth is the project public key as the username and the
secret key as the password. Do not write the key values into a file or a
ticket.

This query returns, for each tool name and level, the call count and the
latency percentiles. Dividing the `ERROR` count by the sum of counts for
that name is the error rate. Add `"tags"` as a dimension when you want the
same numbers split by caller.

```bash
curl -sS -G "http://localhost:3300/api/public/v2/metrics" \
  -u "$NMRV2_LANGFUSE_PUBLIC_KEY:$NMRV2_LANGFUSE_SECRET_KEY" \
  --data-urlencode 'query={
    "view": "observations",
    "metrics": [
      {"measure": "count", "aggregation": "count"},
      {"measure": "latency", "aggregation": "p50"},
      {"measure": "latency", "aggregation": "p90"},
      {"measure": "latency", "aggregation": "p95"},
      {"measure": "latency", "aggregation": "p99"}
    ],
    "dimensions": [{"field": "name"}, {"field": "level"}],
    "filters": [
      {"column": "type", "operator": "=", "value": "TOOL", "type": "string"},
      {"column": "tags", "operator": "any of", "value": ["accountant"], "type": "arrayOptions"}
    ],
    "fromTimestamp": "2026-11-01T00:00:00Z",
    "toTimestamp": "2026-11-19T00:00:00Z",
    "orderBy": [{"field": "name", "direction": "asc"}]
  }'
```

A row looks like `{"name": "mcp:list_transactions", "level": "ERROR", "count_count": 2, "p95_latency": 40}`.
Latency values are milliseconds.

Filter one tool by adding `{"column": "name", "operator": "=", "value": "mcp:list_transactions", "type": "string"}`.
Filter a metadata field, such as the route template, with type `stringObject` and a `key`:

```json
{"column": "metadata", "operator": "=", "value": "/api/accounts/{account_id}/transactions", "type": "stringObject", "key": "route_template"}
```

If `GET /api/public/v2/metrics` returns 404, the local server is Langfuse v3.
Send the same query JSON to `GET /api/public/metrics` instead. The Tracing,
Users, and Sessions screens work on either version. Percentiles still come
from observation latency, not from `duration_ms`.
