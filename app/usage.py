"""Counts the AI calls this app makes, for the "AI models" part of the page.

Calls of the last 30 days are kept in memory. When DATABASE_URL (Postgres) is set they are also
saved there, so the counts survive a restart. Each scan is also summed up per
model, for the test history. Stored: the service, the model, times, results,
numbers and the host name of a scanned site. Never a key, a full URL or any
page text.
"""

import json
import logging
import os
import queue
import threading
import time
from collections import deque
from contextlib import contextmanager
from contextvars import ContextVar
from urllib.parse import urlparse

from app.fixer import llm

logger = logging.getLogger("accesspilot")

_KEEP_SECONDS = 30 * 24 * 3600
_KEEP_EVENTS = 5000
_DAY = 24 * 3600
# The writer closes its connection after this long with nothing to save, so a
# free database that sleeps when unused is left alone.
_IDLE_S = 60
_RETRY_DB_S = 60

PROVIDERS = {
    "api.groq.com": "Groq",
    "generativelanguage.googleapis.com": "Gemini",
    "openrouter.ai": "OpenRouter",
    "api.cloudflare.com": "Cloudflare",
    "api.sambanova.ai": "SambaNova",
    "api.z.ai": "Z.AI",
    "integrate.api.nvidia.com": "NVIDIA",
    "router.requesty.ai": "Requesty",
    "oai.endpoints.kepler.ai.cloud.ovh.net": "OVHcloud",
    "api.kilo.ai": "Kilo",
    "api.clod.io": "CLōD",
    "api.routeway.ai": "Routeway",
    "api.sea-lion.ai": "SEA-LION",
}

# Requests a day that a service does not report in its answers. Gemini's numbers
# come from the AI Studio rate limit page of the account used to test this app.
_GEMINI_DAILY = {
    "gemini-4-hydrogen": 20,
    "gemini-3.8-flash": 20,
    "gemini-3.6-flash": 20,
    "gemini-3-flash-preview": 20,
    "gemini-2.5-flash-lite": 20,
    "gemini-3.5-flash-lite": 500,
    "gemini-3.1-flash-lite": 500,
}
_SHARED_DAILY = {"OpenRouter": 50}  # one budget for all of its free models
_MODEL_DAILY = {"SambaNova": 20}
# Limits that are not a count of requests. Z.AI's come from the Rate Limits page
# of the account used to test this app.
_MODEL_NOTES = {
    ("Z.AI", "glm-4.7-flash"): "1 call at a time",
    ("Z.AI", "glm-4.6v-flash"): "1 call at a time",
    ("Z.AI", "glm-4.5-flash"): "2 calls at a time",
}
_PROVIDER_NOTES = {
    "Cloudflare": "10,000 Neurons a day, shared by its models",
    "Kilo": "200 calls an hour",
}

_COLUMNS = (
    "at", "request", "provider", "model", "outcome", "status", "seconds",
    "limit_requests", "remaining_requests", "answered_by",
)

_RUN_COLUMNS = (
    "at", "site", "seconds", "outcome", "found", "processed", "verified", "models",
)
_KEEP_RUNS = 50  # tests kept for the history
_INSERTS = {
    table: f"INSERT INTO {table} ({', '.join(columns)}) "
    f"VALUES ({', '.join(['%s'] * len(columns))})"
    for table, columns in (("model_calls", _COLUMNS), ("scan_runs", _RUN_COLUMNS))
}

_events: deque[dict] = deque(maxlen=_KEEP_EVENTS)
_runs: deque[dict] = deque(maxlen=_KEEP_RUNS)
# the calls of the scan running in this request, per (service, model)
_run_calls: ContextVar[dict | None] = ContextVar("run_calls", default=None)
_lock = threading.Lock()
_queue: queue.Queue[tuple[str, list]] = queue.Queue(maxsize=1000)
_writer: threading.Thread | None = None
_loaded = threading.Event()  # set once the saved history has been read (or failed)
_storage = "memory"


def _db_url() -> str:
    return os.environ.get("DATABASE_URL", "").strip()


def _number(value) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _outcome(status: int, timed_out: bool) -> str:
    if 200 <= status < 300:
        return "ok"
    if status == 429:
        return "limit reached"
    if status == 0:
        return "timed out" if timed_out else "no connection"
    if status >= 500:
        return "server error"
    return "refused"


def record(call: dict) -> None:
    """Take one attempt from app.fixer.llm."""
    host = str(call.get("host") or "")
    answered_by = call.get("answered_by")
    status = _number(call.get("status")) or 0
    event = {
        "at": time.time(),
        "request": str(call.get("request") or ""),
        "provider": PROVIDERS.get(host, host),
        "model": str(call.get("model") or "")[:200],
        "outcome": _outcome(status, bool(call.get("timed_out"))),
        "status": status,
        "seconds": float(call.get("seconds") or 0),
        "limit_requests": _number(call.get("limit")),
        "remaining_requests": _number(call.get("remaining")),
        "answered_by": str(answered_by)[:200] if isinstance(answered_by, str) else None,
    }
    _save("model_calls", [event[c] for c in _COLUMNS])
    with _lock:
        _events.append(event)
        calls = _run_calls.get()
        if calls is not None:
            key = (event["provider"], event["model"])
            tally = calls.setdefault(
                key, {"ok": 0, "failed": 0, "seconds": 0.0, "fixes": 0, "verified": 0}
            )
            if event["outcome"] == "ok":
                tally["ok"] += 1
                tally["seconds"] += event["seconds"]
            else:
                tally["failed"] += 1


def _save(table: str, values: list) -> None:
    """Hand one row to the writer thread; a no-op without a database."""
    if not _db_url():
        return
    _start_writer()
    try:
        _queue.put_nowait((table, values))
    except queue.Full:
        logger.warning("Too many rows waiting to be saved; one dropped")


@contextmanager
def scan_run(url: str):
    """Sum up the model calls made inside this block as one test.

    The caller fills in outcome, found, processed and verified.
    """
    run = {
        "at": time.time(),
        "site": (urlparse(url).hostname or "")[:200],
        "outcome": "failed",
        "found": None,
        "processed": None,
        "verified": None,
    }
    calls: dict = {}
    token = _run_calls.set(calls)
    started = time.monotonic()
    try:
        yield run
    finally:
        _run_calls.reset(token)
        run["seconds"] = round(time.monotonic() - started, 1)
        # (host, model, verified) for every fix a model wrote
        for host, model, verified in run.pop("fixes", []):
            tally = calls.get((PROVIDERS.get(host, host), model))
            if tally:
                tally["fixes"] += 1
                tally["verified"] += bool(verified)
        run["models"] = [
            {
                "provider": provider,
                "model": model,
                "ok": t["ok"],
                "failed": t["failed"],
                "ok_seconds": round(t["seconds"], 2),
                "fixes": t["fixes"],
                "verified": t["verified"],
            }
            for (provider, model), t in calls.items()
        ]
        _save("scan_runs", [
            json.dumps(run[c]) if c == "models" else run[c] for c in _RUN_COLUMNS
        ])
        with _lock:
            _runs.append(run)


def _start_writer() -> None:
    global _writer
    with _lock:
        if _writer is None or not _writer.is_alive():
            _writer = threading.Thread(target=_write_loop, daemon=True)
            _writer.start()


def _connect():
    import psycopg  # only needed when a database is configured

    conn = psycopg.connect(_db_url(), connect_timeout=10, autocommit=True)
    conn.execute(
        "CREATE TABLE IF NOT EXISTS model_calls ("
        "id BIGSERIAL PRIMARY KEY, at DOUBLE PRECISION NOT NULL, request TEXT, "
        "provider TEXT NOT NULL, model TEXT NOT NULL, outcome TEXT NOT NULL, "
        "status INTEGER, seconds DOUBLE PRECISION, limit_requests INTEGER, "
        "remaining_requests INTEGER, answered_by TEXT)"
    )
    conn.execute(
        "CREATE TABLE IF NOT EXISTS scan_runs ("
        "id BIGSERIAL PRIMARY KEY, at DOUBLE PRECISION NOT NULL, site TEXT, "
        "seconds DOUBLE PRECISION, outcome TEXT, found INTEGER, "
        "processed INTEGER, verified INTEGER, models TEXT NOT NULL)"
    )
    return conn


def _load_history(conn, before: float) -> None:
    """Put the saved calls of the last week in front of this run's calls."""
    rows = conn.execute(
        f"SELECT {', '.join(_COLUMNS)} FROM model_calls "
        "WHERE at >= %s AND at < %s ORDER BY at DESC LIMIT %s",
        (before - _KEEP_SECONDS, before, _KEEP_EVENTS),
    ).fetchall()
    saved = [dict(zip(_COLUMNS, row, strict=True)) for row in reversed(rows)]
    run_rows = conn.execute(
        f"SELECT {', '.join(_RUN_COLUMNS)} FROM scan_runs "
        "WHERE at < %s ORDER BY at DESC LIMIT %s",
        (before, _KEEP_RUNS),
    ).fetchall()
    saved_runs = [dict(zip(_RUN_COLUMNS, row, strict=True)) for row in reversed(run_rows)]
    for run in saved_runs:
        run["models"] = json.loads(run["models"])
    with _lock:
        newer = list(_events)
        _events.clear()
        _events.extend(saved + newer)
        newer_runs = list(_runs)
        _runs.clear()
        _runs.extend(saved_runs + newer_runs)
    conn.execute("DELETE FROM model_calls WHERE at < %s", (before - 30 * _DAY,))


def _write_loop() -> None:
    global _storage
    started = time.time()
    conn = None
    history_read = False
    failures = 0
    pending: tuple[str, list] | None = None
    while True:
        try:
            if conn is None:
                conn = _connect()
            if not history_read:
                _load_history(conn, started)
                history_read = True
            _storage = "database"
            _loaded.set()
            if pending is None:
                pending = _queue.get(timeout=_IDLE_S)
            conn.execute(_INSERTS[pending[0]], pending[1])
            pending = None
            failures = 0
        except queue.Empty:
            conn.close()
            conn = None
            pending = _queue.get()  # sleep until there is something to save
        except Exception as e:  # noqa: BLE001  (a database problem must not spread)
            # the error text can carry the connection string, so log its type only
            logger.warning("Could not use the database: %s", type(e).__name__)
            _loaded.set()
            if conn is not None:
                conn.close()
                conn = None
            failures += 1
            if failures == 1:  # usually an idle connection that was dropped
                time.sleep(1)
                continue
            _storage = "memory (database unreachable)"
            if failures > 3:
                pending = None  # give up on this one row, not on the rest
            time.sleep(_RETRY_DB_S)


def _daily_limit(provider: str, model: str) -> int | None:
    if provider == "Gemini":
        return _GEMINI_DAILY.get(model)
    return _SHARED_DAILY.get(provider) or _MODEL_DAILY.get(provider)


def _most_in_a_day(times: list[float]) -> int:
    """The most of these moments (oldest first) that fall inside any 24 hours."""
    best = first = 0
    for last, at in enumerate(times):
        while at - times[first] >= _DAY:
            first += 1
        best = max(best, last - first + 1)
    return best


def _before_refusal(events: list[dict], provider: str) -> int:
    """The most calls a service answered on one UTC day before it said no more."""
    answered: dict[int, int] = {}
    refused: dict[int, int] = {}
    for e in events:
        if e["provider"] != provider:
            continue
        day = int(e["at"] // _DAY)
        if e["outcome"] == "ok":
            answered[day] = answered.get(day, 0) + 1
        elif e["outcome"] == "limit reached":
            refused.setdefault(day, answered.get(day, 0))
    return max(refused.values(), default=0)


def _describe_limit(entry: dict, events: list[dict], times: list[float]) -> None:
    """Say what is known about a model's limit, and how it is known."""
    provider = entry["provider"]
    seen = _most_in_a_day(times)
    note = _MODEL_NOTES.get((provider, entry["model"])) or _PROVIDER_NOTES.get(provider)
    estimate = None
    if provider in _PROVIDER_NOTES:
        count = _before_refusal(events, provider)
        if count:
            estimate = f"about {count} calls a day before the service said no"
    if estimate is None and seen and entry["limit"] is None:
        estimate = f"at least {seen} calls a day"

    if entry["limit"] is not None:
        note = f"{entry['limit']} calls a day"
        basis = "reported" if entry["limit_source"].startswith("reported") else "documented"
    elif note:
        basis = "documented"
    elif estimate:
        note, basis, estimate = estimate, "estimated", None
    else:
        note, basis = "Still unverified", "unverified"
    entry.update(limit_note=note, limit_basis=basis, limit_estimate=estimate, seen_day=seen)


def snapshot(log_size: int = 50) -> dict:
    """Everything the page shows."""
    if _db_url():
        _start_writer()
        _loaded.wait(timeout=8)
    now = time.time()
    with _lock:
        events = [e for e in _events if e["at"] >= now - _KEEP_SECONDS]
        runs = list(_runs)[::-1]

    models: dict[tuple[str, str], dict] = {}

    def row(provider: str, model: str) -> dict:
        return models.setdefault((provider, model), {
            "provider": provider, "model": model, "configured": False,
            "resting_seconds": 0, "calls_day": 0, "calls_week": 0, "ok_day": 0,
            "failed_day": 0, "average_seconds": None, "limit": None,
            "remaining": None, "limit_source": None, "last_answered_by": None,
            "calls_all": 0, "ok_all": 0, "failures": {}, "fastest_seconds": None,
            "slowest_seconds": None, "fixes": 0, "verified": 0, "recent": [],
        })

    for state in llm.route_states():
        entry = row(PROVIDERS.get(state["host"], state["host"]), state["model"])
        entry["configured"] = True
        entry["resting_seconds"] = state["resting_seconds"]

    ok_seconds: dict[tuple[str, str], list[float]] = {}
    ok_times: dict[tuple[str, str], list[float]] = {}
    last_outcome: dict[tuple[str, str], str] = {}
    shared_used: dict[str, int] = {}
    switches = []
    previous: dict[str, dict] = {}  # request id -> its last attempt
    for e in events:
        key = (e["provider"], e["model"])
        entry = row(*key)
        entry["calls_all"] += 1
        if e["at"] >= now - 7 * _DAY:
            entry["calls_week"] += 1
        in_day = e["at"] >= now - _DAY
        if in_day:
            last_outcome[key] = e["outcome"]
            entry["calls_day"] += 1
            entry["ok_day" if e["outcome"] == "ok" else "failed_day"] += 1
            shared_used[e["provider"]] = shared_used.get(e["provider"], 0) + 1
        if e["outcome"] == "ok":
            entry["ok_all"] += 1
            ok_seconds.setdefault(key, []).append(e["seconds"])
            ok_times.setdefault(key, []).append(e["at"])
            entry["last_answered_by"] = e["answered_by"]
        else:
            entry["failures"][e["outcome"]] = entry["failures"].get(e["outcome"], 0) + 1
        if e["remaining_requests"] is not None and in_day:
            entry["limit"] = e["limit_requests"]
            entry["remaining"] = e["remaining_requests"]
            entry["limit_source"] = "reported by the service"
        last = previous.get(e["request"])
        if last and (last["provider"], last["model"]) != key and last["outcome"] != "ok":
            switches.append({
                "at": e["at"],
                "from": f"{last['provider']} · {last['model']}",
                "to": f"{e['provider']} · {e['model']}",
                "reason": last["outcome"],
            })
        previous[e["request"]] = e

    for key, entry in models.items():
        seconds = ok_seconds.get(key)
        if seconds:
            entry["average_seconds"] = round(sum(seconds) / len(seconds), 2)
            entry["fastest_seconds"] = min(seconds)
            entry["slowest_seconds"] = max(seconds)
        limit = _daily_limit(*key)
        if entry["limit_source"] is None and limit:
            provider = key[0]
            shared = provider in _SHARED_DAILY
            used = shared_used.get(provider, 0) if shared else entry["calls_day"]
            entry["limit"] = limit
            # a refusal means the count below would be wrong: calls made
            # elsewhere with the same key are not seen here
            refused = last_outcome.get(key) == "limit reached"
            entry["remaining"] = None if refused else max(0, limit - used)
            entry["limit_source"] = (
                "documented, shared by this service" if shared else "documented"
            )

    for run in runs[::-1]:  # oldest first
        for m in run["models"]:
            entry = row(m["provider"], m["model"])
            entry["fixes"] += m.get("fixes", 0)
            entry["verified"] += m.get("verified", 0)
            entry["recent"] = [*entry["recent"], {
                "at": run["at"], "ok": m["ok"], "failed": m["failed"],
            }][-10:]
    for key, entry in models.items():
        _describe_limit(entry, events, ok_times.get(key, []))

    current = next((e for e in reversed(events) if e["outcome"] == "ok"), None)
    return {
        "storage": _storage if _db_url() else "memory",
        "now": now,
        "running": [
            {
                "provider": PROVIDERS.get(r["host"], r["host"]),
                "model": r["model"],
                "since": r["since"],
            }
            for r in llm.running()
        ],
        "runs": runs,
        "current": current and {
            "at": current["at"], "provider": current["provider"],
            "model": current["model"], "answered_by": current["answered_by"],
        },
        "models": sorted(
            models.values(),
            key=lambda m: (-m["calls_day"], not m["configured"], m["provider"]),
        ),
        "switches": switches[::-1][:log_size],
        "log": [
            {k: e[k] for k in ("at", "provider", "model", "outcome", "status",
                               "seconds", "answered_by")}
            for e in events[::-1][:log_size]
        ],
    }
