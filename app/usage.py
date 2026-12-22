"""Counts the AI calls this app makes, for the "AI models" part of the page.

Calls are kept in memory. When DATABASE_URL (Postgres) is set they are also
saved there, so the counts survive a restart. Only the service, the model, the
time, the result and numbers are stored: no key, no URL and no page text.
"""

import logging
import os
import queue
import threading
import time
from collections import deque

from app.fixer import llm

logger = logging.getLogger("accesspilot")

_KEEP_SECONDS = 7 * 24 * 3600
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

_COLUMNS = (
    "at", "request", "provider", "model", "outcome", "status", "seconds",
    "limit_requests", "remaining_requests", "answered_by",
)

_events: deque[dict] = deque(maxlen=_KEEP_EVENTS)
_lock = threading.Lock()
_queue: queue.Queue[dict] = queue.Queue(maxsize=1000)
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
    if _db_url():
        _start_writer()
        try:
            _queue.put_nowait(event)
        except queue.Full:
            logger.warning("Too many model calls waiting to be saved; one dropped")
    with _lock:
        _events.append(event)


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
    return conn


def _load_history(conn, before: float) -> None:
    """Put the saved calls of the last week in front of this run's calls."""
    rows = conn.execute(
        f"SELECT {', '.join(_COLUMNS)} FROM model_calls "
        "WHERE at >= %s AND at < %s ORDER BY at DESC LIMIT %s",
        (before - _KEEP_SECONDS, before, _KEEP_EVENTS),
    ).fetchall()
    saved = [dict(zip(_COLUMNS, row, strict=True)) for row in reversed(rows)]
    with _lock:
        newer = list(_events)
        _events.clear()
        _events.extend(saved + newer)
    conn.execute("DELETE FROM model_calls WHERE at < %s", (before - 30 * _DAY,))


def _write_loop() -> None:
    global _storage
    started = time.time()
    conn = None
    history_read = False
    failures = 0
    pending: dict | None = None
    insert = (
        f"INSERT INTO model_calls ({', '.join(_COLUMNS)}) "
        f"VALUES ({', '.join(['%s'] * len(_COLUMNS))})"
    )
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
            conn.execute(insert, [pending[c] for c in _COLUMNS])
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
                pending = None  # give up on this one call, not on the rest
            time.sleep(_RETRY_DB_S)


def _daily_limit(provider: str, model: str) -> int | None:
    if provider == "Gemini":
        return _GEMINI_DAILY.get(model)
    return _SHARED_DAILY.get(provider) or _MODEL_DAILY.get(provider)


def snapshot(log_size: int = 50) -> dict:
    """Everything the page shows."""
    if _db_url():
        _start_writer()
        _loaded.wait(timeout=8)
    now = time.time()
    with _lock:
        events = [e for e in _events if e["at"] >= now - _KEEP_SECONDS]

    models: dict[tuple[str, str], dict] = {}

    def row(provider: str, model: str) -> dict:
        return models.setdefault((provider, model), {
            "provider": provider, "model": model, "configured": False,
            "resting_seconds": 0, "calls_day": 0, "calls_week": 0, "ok_day": 0,
            "failed_day": 0, "average_seconds": None, "limit": None,
            "remaining": None, "limit_source": None, "last_answered_by": None,
        })

    for state in llm.route_states():
        entry = row(PROVIDERS.get(state["host"], state["host"]), state["model"])
        entry["configured"] = True
        entry["resting_seconds"] = state["resting_seconds"]

    ok_seconds: dict[tuple[str, str], list[float]] = {}
    last_outcome: dict[tuple[str, str], str] = {}
    shared_used: dict[str, int] = {}
    switches = []
    previous: dict[str, dict] = {}  # request id -> its last attempt
    for e in events:
        key = (e["provider"], e["model"])
        entry = row(*key)
        entry["calls_week"] += 1
        in_day = e["at"] >= now - _DAY
        last_outcome[key] = e["outcome"]
        if in_day:
            entry["calls_day"] += 1
            entry["ok_day" if e["outcome"] == "ok" else "failed_day"] += 1
            shared_used[e["provider"]] = shared_used.get(e["provider"], 0) + 1
        if e["outcome"] == "ok":
            ok_seconds.setdefault(key, []).append(e["seconds"])
            entry["last_answered_by"] = e["answered_by"]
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

    current = next((e for e in reversed(events) if e["outcome"] == "ok"), None)
    return {
        "storage": _storage if _db_url() else "memory",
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
