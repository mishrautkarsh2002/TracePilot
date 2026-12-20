# TracePilot

A local incident investigation workbench for sanitized telemetry. Explore a failed request, compare competing causes, inspect cited signals and record a human review. The default path uses Python's standard library with no API key, hosted inference, package installation or network downloads.

## Run

Use a maintained Python 3 release (3.11+ recommended). From this directory:

```sh
python3 server.py
```

Open http://127.0.0.1:8765 and choose **Simulate incident**. Follow an evidence link, review the top hypothesis and export the JSON report. **Import JSON** accepts a snapshot shaped like [example.json](example.json). Stop with Ctrl+C. No background service is installed.

## How it works

```mermaid
flowchart LR
  Snapshot --> Validate --> SQLite
  Simulator --> Validate
  SQLite --> Worker --> Ranker --> Report
  Report --> Dashboard --> Review
  Report --> MCP
```

1. SQLite WAL holds a durable queue. A single worker claims work transactionally and retries failed investigations up to three attempts. Startup requeues interrupted work. Run one server process per database.
2. Investigations group the last 900 seconds of evidence by service. A small multinomial naive Bayes model estimates token log likelihood relative to uniform vocabulary using Laplace smoothing. It learns word counts from eight hand-authored diagnostic profiles. Each observed token counts once per service. Each distinct threshold breach adds three points. Scores are relative and uncalibrated.
3. The system retains up to three hypotheses. A likely diagnosis needs a metric breach, two matching terms and a one-point lead over any runner-up. Deployment events provide context only. Evidence IDs are one-based indexes in the input. The runbook recommends checks. No shell commands or production changes are executed.
4. A human may accept or reject the leading hypothesis once. Export includes the snapshot and decision. Remove sensitive data before importing or sharing.

## HTTP interface

```sh
curl -H 'Content-Type: application/json' -H 'Idempotency-Key: example-1' \
  --data-binary @example.json http://127.0.0.1:8765/api/incidents
curl http://127.0.0.1:8765/api/incidents/1
```

| Method | Path | Purpose |
|---|---|---|
| GET | /health | Storage probe |
| POST | /api/demo | Submit a synthetic alert with an empty JSON object |
| POST | /api/incidents | Queue a snapshot, return 202 and its ID |
| GET | /api/incidents | List the newest 100 |
| GET | /api/incidents/{id} | Fetch state, payload, ranking and decision |
| POST | /api/review | Record {"id":1,"decision":"accepted"} or rejected |

Each alert contains a title and 1–150 events, up to 128 KiB total. Services are gateway, checkout, inventory, payments and catalog. Each event has service, kind and integer age_s relative to the alert. Logs, spans and deploys carry text. Metrics use name and numeric value. See LIMITS in engine.py for units and thresholds. A span is a textual observation, not a full distributed trace.

## Optional local integrations

- Set TRACEPILOT_LLM=1 to request a short summary from a local llama.cpp server with an openly licensed model at 127.0.0.1:8080, alias local. Only the ranked service names, diagnostic labels and corroboration flags enter the prompt. The summary has no control over ranking or actions. Inference failures fall back to the base report. No weights are bundled.
- For a local MCP client, use python3 with the absolute path of mcp_stdio.py as its argument and set TRACEPILOT_DB to the same absolute database path used by the server. The minimal stdio server exposes recent_incidents and diagnosis (integer id), using a read-only SQLite connection. It omits raw events. Only connect trusted clients.

## Checks

```sh
python3 -m unittest -v
python3 lab.py
```

The benchmark crosses eight fault types with five service names and two message variants. It checks cause and service together. All examples share the hand-authored taxonomy and explicit fault metrics. Perfect fixture scores do not estimate production accuracy. Evaluate with separately labeled, redacted incidents before relying on a ranking.

## Operational boundaries

Local demonstration only. HTTP binds to loopback. Set TRACEPILOT_TOKEN to require a bearer token on API routes. The browser keeps it in memory. Use PORT to override 8765. SQLite stores plaintext indefinitely. Set TRACEPILOT_DB outside the checkout for real use. Keep the database and its WAL files private. No public ingress, multi-user identity, automatic remediation, live observability connectors or managed retention are included. The simulator creates snapshots, not a running microservice cluster.

MIT licensed. The core runtime has no third-party dependencies.
