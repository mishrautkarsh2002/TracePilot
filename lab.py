"""Deterministic fault snapshots. Expected labels stay outside alert payloads."""
from engine import SERVICES, investigate

FAULTS = {
    "pool": ("SQL acquire blocked", "database clients waiting", "pool_pct", 99),
    "memory": ("heap allocation error", "OOMKilled after memory spike", "memory_pct", 98),
    "cache": ("redis reconnect loop", "cache unavailable", "cache_errors_pct", 80),
    "cpu": ("scheduler contention spike", "quota throttled", "throttled_pct", 74),
    "config": ("missing variable at boot", "invalid settings", "config_errors", 6),
    "release": ("unexpected payload shape", "schema incompatible", "decode_errors", 26),
    "upstream": ("gateway deadline exceeded", "circuit breaker tripped", "upstream_ms", 3200),
    "disk": ("no space left", "volume full", "disk_pct", 100),
}


def simulate(fault, index=0):
    msg1, msg2, metric, value = FAULTS[fault]
    service = SERVICES[index % 5]
    other = SERVICES[(index + 1) % 5]
    events = []

    def add(s, kind, age, **fields):
        events.append(dict(service=s, kind=kind, age_s=age, **fields))

    add(other, "deploy", 570, text="Release v2.8.1 rolled out")
    add(other, "metric", 90, name="cpu_pct", value=46)
    add(other, "log", 38, text="retry after timeout")
    add(service, "span", 28, text="POST /orders returned 503")
    add(service, "metric", 24, name=metric, value=value)
    add(service, "log", 19, text=msg1 if index % 2 == 0 else msg2)
    add(other, "metric", 1600, name="disk_pct", value=99)
    return {"title": "Elevated errors on POST /orders", "events": events}


if __name__ == "__main__":
    correct = top3 = 0
    for fault in FAULTS:
        for i in range(10):
            alert = simulate(fault, i)
            results = investigate(alert)["ranked"]
            keys = [(h["cause"], h["service"]) for h in results]
            expected = (fault, SERVICES[i % 5])
            correct += bool(keys and keys[0] == expected)
            top3 += expected in keys
    print(f"Synthetic fixtures only | top-1 {correct}/80 | top-3 {top3}/80")
