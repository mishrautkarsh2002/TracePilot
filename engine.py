"""Read-only investigation tools and a multinomial naive Bayes ranker."""
import math
import re
from collections import Counter
from urllib.request import Request, urlopen
import json

# Each entry has a human label, diagnostic vocabulary, corroborating
# measurements, and a runbook. Numeric signals use explicit units.
BOOK = {
    "pool": ("Database pool saturation",
             "pool connection checkout timed out database wait clients exhausted SQL acquire",
             {"pool_pct": 95, "waiters": 5},
             "Compare active queries with pool limits. Check for leaked transactions before resizing."),
    "memory": ("Memory pressure",
               "heap allocation failed out memory garbage collector killed OOMKilled resident memory",
               {"memory_pct": 92, "restarts": 2},
               "Compare heap profiles and container limits. Check whether retained objects grow across requests."),
    "cache": ("Cache unavailable",
              "redis cache connection refused unavailable reconnect timeout socket cache miss",
              {"cache_errors_pct": 30, "cache_miss_pct": 85},
              "Verify cache health and connectivity. Check fallback capacity before shifting traffic."),
    "cpu": ("CPU throttling",
            "cpu quota throttled scheduler latency contention high load compute limit",
            {"cpu_pct": 95, "throttled_pct": 20},
            "Check CPU quotas and hot paths. Compare request volume against the last healthy interval."),
    "config": ("Configuration mismatch",
               "invalid configuration missing environment variable endpoint startup settings config required",
               {"config_errors": 1, "startup_failures": 2},
               "Compare configuration keys against a known good release without exposing secret values."),
    "release": ("Release regression",
                "schema incompatible payload unexpected field version deployment validation deserialize contract",
                {"contract_errors": 3, "decode_errors": 3},
                "Compare schema versions and run a compatibility test against the previous release."),
    "upstream": ("Dependency timeout",
                 "upstream deadline exceeded downstream service gateway timeout retry circuit breaker open",
                 {"upstream_ms": 1500, "retry_pct": 25},
                 "Inspect the slowest dependency span and retry budget. Verify downstream availability."),
    "disk": ("Storage exhaustion",
             "disk volume full write failed no space left device filesystem inode",
             {"disk_pct": 95, "inode_pct": 95},
             "Inspect volume usage and retention. Verify backups before any cleanup."),
}
LIMITS = {name: value for _, _, metrics, _ in BOOK.values() for name, value in metrics.items()}
SERVICES = ("gateway", "checkout", "inventory", "payments", "catalog")
KINDS = ("log", "metric", "span", "deploy")


def tokens(text):
    return re.findall(r"[a-z]+", text.lower())


TRAIN = {k: Counter(tokens(v[1])) for k, v in BOOK.items()}
VOCAB = set().union(*TRAIN.values())


def validate(alert):
    if not isinstance(alert, dict) or set(alert) != {"title", "events"}:
        raise ValueError("Expected title and events")
    if not isinstance(alert["title"], str) or not 1 <= len(alert["title"].strip()) <= 140:
        raise ValueError("Invalid title")
    events = alert["events"]
    if not isinstance(events, list) or not 1 <= len(events) <= 150:
        raise ValueError("Expected 1–150 events")
    for e in events:
        if not isinstance(e, dict) or e.get("service") not in SERVICES or e.get("kind") not in KINDS:
            raise ValueError("Unknown service or event type")
        fields = {"service", "kind", "age_s"}
        if type(e.get("age_s")) is not int or not 0 <= e["age_s"] <= 86400:
            raise ValueError("Invalid age in seconds")
        if e["kind"] == "metric":
            fields.update(("name", "value"))
            n, v = e.get("name"), e.get("value")
            if not isinstance(n, str) or n not in LIMITS or type(v) not in (int, float):
                raise ValueError("Invalid measurement")
            if not 0 <= v <= (100 if n.endswith("_pct") else 1e12):
                raise ValueError("Out of range measurement")
        else:
            fields.add("text")
            if not isinstance(e.get("text"), str) or not 1 <= len(e["text"]) <= 500:
                raise ValueError("Invalid event text")
        if fields != set(e):
            raise ValueError("Unexpected event fields")
    return alert


def investigate(alert):
    validate(alert)
    ranked = []
    for service in SERVICES:
        rows = [(i, e) for i, e in enumerate(alert["events"], 1)
                if e["service"] == service and e["age_s"] <= 900]
        if not rows:
            continue
        words = {i: set(tokens(e["text"])) & VOCAB for i, e in rows
                 if e["kind"] in ("log", "span")}
        # Binary word counts prevent repeated log lines from dominating the rank.
        doc = set().union(*words.values())
        for key, (name, _, metrics, action) in BOOK.items():
            counts = TRAIN[key]
            log_ratio = sum(math.log((counts[w] + 1) * len(VOCAB) /
                                     (sum(counts.values()) + len(VOCAB))) for w in sorted(doc))
            hits = [i for i, e in rows if e["kind"] == "metric" and
                    e["name"] in metrics and e["value"] >= metrics[e["name"]]]
            matching = [i for i, ws in words.items() if ws.intersection(counts)]
            if not hits and not matching:
                continue
            signals = {alert["events"][i-1].get("name") for i in hits}
            score = log_ratio + 3 * len(signals)
            if score < 0.4:
                continue
            ranked.append(dict(cause=key, label=name, service=service, score=round(score, 3),
                               evidence=hits[:3] + matching[:3], action=action,
                               corroborated=bool(hits and len(doc.intersection(counts)) >= 2)))
    ranked.sort(key=lambda x: -x["score"])
    clear = ranked and ranked[0]["corroborated"] and (
        len(ranked) == 1 or ranked[0]["score"] - ranked[1]["score"] >= 1)
    return {"verdict": "Likely cause" if clear else "Needs investigation",
            "ranked": ranked[:3], "changes": [i for i, e in enumerate(alert["events"], 1)
                                             if e["kind"] == "deploy" and e["age_s"] <= 900]}


def summarize(result):
    """Optional local llama.cpp server. Never forward raw logs or model-generated actions."""
    if not result["ranked"]:
        return ""
    prompt = "Summarize this tentative ranking in two sentences. Avoid claiming certainty. " + json.dumps(
        [[h["service"], h["label"], h["corroborated"]] for h in result["ranked"]])
    data = json.dumps({"model": "local", "messages": [{"role": "user", "content": prompt}],
                       "max_tokens": 120, "temperature": 0}).encode()
    req = Request("http://127.0.0.1:8080/v1/chat/completions", data,
                  {"Content-Type": "application/json"})
    with urlopen(req, timeout=20) as response:
        return str(json.loads(response.read(65536))["choices"][0]["message"]["content"])[:900]
