import json
import logging
import os
import time
import uuid
from contextvars import ContextVar
from pathlib import Path
from typing import NamedTuple
from urllib.parse import urlparse

import requests
from dotenv import dotenv_values, load_dotenv

_ENV_FILE = Path(__file__).resolve().parents[2] / ".env"

# load_dotenv() runs once, for the settings other modules read at import time.
# Remember what it added, so that for the LLM settings below a copy that came
# from the file is never mistaken for a variable set in the real environment.
_names_before = set(os.environ)
load_dotenv(_ENV_FILE)
_LOADED_FROM_FILE = {k: v for k, v in os.environ.items() if k not in _names_before}

_DEFAULT_BASE_URL = "https://api.groq.com/openai/v1"
_DEFAULT_MODEL = "openai/gpt-oss-20b"
_DEFAULT_TIMEOUT = 60
# Groq counts its limits per model, so another model still works when one is used up.
_GROQ_FALLBACK_MODELS = "openai/gpt-oss-120b,openai/gpt-oss-20b,qwen/qwen3.8-27b"
# Other companies, used only when their key is set, in this order:
# (key setting, models setting, base URL, default models)
# Limits and terms for each are in ALL_FREE_AI_MODEL_INTEGRATION.md.
_EXTRA_PROVIDERS = (
    (
        "GEMINI_API_KEY",
        "GEMINI_MODELS",
        "https://generativelanguage.googleapis.com/v1beta/openai",
        (
            "gemini-3-flash-preview,gemini-3.8-flash,gemini-3.6-flash,"
            "gemini-4-hydrogen,gemini-3.5-flash-lite,gemini-3.1-flash-lite"
        ),
    ),
    (
        "OPENROUTER_API_KEY",
        "OPENROUTER_MODELS",
        "https://openrouter.ai/api/v1",
        (
            "z-ai/glm-5.3:free,google/gemma-4-31b-it:free,"
            "nvidia/nemotron-3.5-super-vl:free"
        ),
    ),
    (  # also needs CLOUDFLARE_ACCOUNT_ID
        "CLOUDFLARE_API_TOKEN",
        "CLOUDFLARE_MODELS",
        "https://api.cloudflare.com/client/v4/accounts/{account_id}/ai/v1",
        "@cf/openai/gpt-oss-120b,@cf/openai/gpt-oss-20b,@cf/qwen/qwen3.8-27b",
    ),
    (
        "SAMBANOVA_API_KEY",
        "SAMBANOVA_MODELS",
        "https://api.sambanova.ai/v1",
        "gpt-oss-120b,gemma-4-31B-it",
    ),
    (
        "ZAI_API_KEY",
        "ZAI_MODELS",
        "https://api.z.ai/api/paas/v4",
        "glm-4.7-flash,glm-4.5-flash,glm-4.6v-flash",
    ),
    (  # NVIDIA allows prototyping and testing only, not production
        "NVIDIA_API_KEY",
        "NVIDIA_MODELS",
        "https://integrate.api.nvidia.com/v1",
        "z-ai/glm-5.3-flash,nvidia/nemotron-3.5-lightning-30b-a3b",
    ),
    (
        "REQUESTY_API_KEY",
        "REQUESTY_MODELS",
        "https://router.requesty.ai/v1",
        "google/gemma-4-31b-it,nvidia/nemotron-3-super-120b-a12b",
    ),
    (
        "CLOD_API_KEY",
        "CLOD_MODELS",
        "https://api.clod.io/v1",
        "clod/gemma-4-31b-it,clod/qwen3p5-9b",
    ),
    (
        "ROUTEWAY_API_KEY",
        "ROUTEWAY_MODELS",
        "https://api.routeway.ai/v1",
        ",".join(
            f"gemma-4-26b-a4b-it-{name}:free"
            for name in (
                "darksoul", "meromero", "musica", "moonlight", "luminous", "chimerax"
            )
        ),
    ),
    (  # the trial key is not for production or commercial use
        "SEALION_API_KEY",
        "SEALION_MODELS",
        "https://api.sea-lion.ai/v1",
        (
            "aisingapore/Qwen-SEA-LION-v5-397B-A17B-Plus-NVFP4,"
            "aisingapore/Qwen-SEA-LION-v5-27B,"
            "aisingapore/Nemotron-SEA-LION-v4.8-120B-A12B,"
            "aisingapore/Qwen-SEA-LION-v4.5-27B-IT,"
            "aisingapore/Gemma-SEA-LION-v4-27B-IT"
        ),
    ),
)
# Services that answer without any key. Page content is sent to them, so each is
# used only when named in KEYLESS_PROVIDERS: (name, base URL, models).
_KEYLESS_PROVIDERS = (
    (
        "ovh",
        "https://oai.endpoints.kepler.ai.cloud.ovh.net/v1",
        "gpt-oss-120b,gpt-oss-20b,Qwen3.8-27B",
    ),
    (
        "kilo",
        "https://api.kilo.ai/api/gateway",
        # fastest first in tools/benchmark_free_models.py
        (
            "upstage/solar-mini-4-5-free,"
            "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free,"
            "kilo-auto/free,nvidia/nemotron-3.5-super-vl:free,"
            "stealth/glyph-cluster,recursive/flint-v1.1:free,"
            "liquid/lfm-3-1.7b:free,nvidia/nemotron-3.5-lightning:free"
        ),
    ),
)
# Failed the easiest test level (tools/benchmark_tiers.py): asked only when
# nothing else can answer.
_LAST_RESORT = frozenset(
    {
        "glm-4.6v-flash",
        "gemma-4-26b-a4b-it-chimerax:free",
        "aisingapore/Qwen-SEA-LION-v4.5-27B-IT",
        "aisingapore/Gemma-SEA-LION-v4-27B-IT",
        "nvidia/nemotron-3.5-lightning:free",
    }
)
# While every model is being measured: the model asked the least goes first, so
# all of them get turns and each reaches its own limit. Set SPREAD_CALLS to False
# to go back to the fixed order above.
SPREAD_CALLS = True
# These have already answered many scans, so they join after the others have had
# _HEAD_START turns each.
_TESTED_WELL = frozenset(
    {
        "openai/gpt-oss-120b",
        "openai/gpt-oss-20b",
        "qwen/qwen3.8-27b",
        "gemini-3.5-flash-lite",
        "gemini-3.1-flash-lite",
        "nvidia/nemotron-3.5-super-vl:free",
        "glm-4.5-flash",
        "clod/gemma-4-31b-it",
        "gemma-4-26b-a4b-it-darksoul:free",
        "gemma-4-26b-a4b-it-musica:free",
        "aisingapore/Qwen-SEA-LION-v5-397B-A17B-Plus-NVFP4",
        "aisingapore/Qwen-SEA-LION-v5-27B",
        "aisingapore/Nemotron-SEA-LION-v4.8-120B-A12B",
        "aisingapore/Qwen-SEA-LION-v4.5-27B-IT",
        "aisingapore/Gemma-SEA-LION-v4-27B-IT",
        "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free",
        "kilo-auto/free",
        "stealth/glyph-cluster",
        "liquid/lfm-3-1.7b:free",
        "nvidia/nemotron-3.5-lightning:free",
    }
)
_HEAD_START = 30
# How long a backup provider is left alone after an error that will not fix itself.
_BROKEN_S = 3600

LLM_MAX_ATTEMPTS = 3
_RETRY_STATUSES = {429, 500, 502, 503, 504}
_MAX_BACKOFF_S = 10
# A limit that clears sooner than this is worth waiting for.
_WORTH_WAITING_S = 60
# One request stops switching models after this long, however many are left.
_MAX_REQUEST_S = 180
QUOTA_MESSAGE = (
    "The AI provider's usage limit is used up on every configured model. "
    "Try again later."
)

logger = logging.getLogger("accesspilot")

# (base URL, model) -> time.monotonic() after which it may be tried again.
_cooling_until: dict[tuple[str, str], float] = {}
# (base URL, model) -> rate limits in a row that did not say when to come back.
_refusals: dict[tuple[str, str], int] = {}
# (base URL, model) -> turns it has had since the process started (SPREAD_CALLS).
_asked: dict[tuple[str, str], int] = {}

SUPPORTS_IMAGES = False

# Set by the application to be told about every attempt (see app/usage.py).
# It gets plain facts only: never a key, a full URL or any prompt text.
on_call = None


class LLMError(Exception):
    pass


class LLMUnavailable(LLMError):
    pass


class LLMQuotaExceeded(LLMError):
    """Every configured model is rate limited or failing."""


class _Route(NamedTuple):
    base_url: str
    api_key: str
    model: str
    primary: bool  # the main model: LLM_MODEL with LLM_API_KEY


def _setting(name: str, default: str = "") -> str:
    """Read an LLM setting at call time.

    A variable set in the real environment wins. Otherwise the value comes from
    the .env file as it is now, so creating or editing it needs no restart.
    """
    value = os.environ.get(name)
    if value is None or value == _LOADED_FROM_FILE.get(name):
        value = dotenv_values(_ENV_FILE).get(name)
    return value or default


def _api_key() -> str:
    return _setting("LLM_API_KEY")


def _base_url() -> str:
    return _setting("LLM_BASE_URL", _DEFAULT_BASE_URL).rstrip("/")


def _model() -> str:
    return _setting("LLM_MODEL", _DEFAULT_MODEL)


def _timeout() -> int:
    try:
        return int(_setting("LLM_TIMEOUT", str(_DEFAULT_TIMEOUT)))
    except ValueError:
        return _DEFAULT_TIMEOUT


def _names(text: str) -> list[str]:
    return [name.strip() for name in text.split(",") if name.strip()]


def _models(base_url: str) -> list[str]:
    """The main model first, then the ones to switch to when it is rate limited."""
    default = _GROQ_FALLBACK_MODELS if base_url == _DEFAULT_BASE_URL else ""
    fallbacks = _setting("LLM_FALLBACK_MODELS", default)
    if fallbacks.strip().lower() == "none":
        fallbacks = ""
    return list(dict.fromkeys([_model(), *_names(fallbacks)]))


def _routes() -> list[_Route]:
    """Every (provider, model) pair that has a key, in the order to try them."""
    routes = []
    if _api_key():
        base_url = _base_url()
        routes = [
            _Route(base_url, _api_key(), m, i == 0)
            for i, m in enumerate(_models(base_url))
        ]
    for key_name, models_name, base_url, default_models in _EXTRA_PROVIDERS:
        api_key = _setting(key_name)
        if "{account_id}" in base_url:
            account_id = _setting("CLOUDFLARE_ACCOUNT_ID")
            base_url = base_url.format(account_id=account_id)
            api_key = api_key if account_id else ""
        if api_key:
            models = _names(_setting(models_name, default_models))
            routes += [_Route(base_url, api_key, m, False) for m in models]
    enabled = _names(_setting("KEYLESS_PROVIDERS").lower())
    for name, base_url, models in _KEYLESS_PROVIDERS:
        if name in enabled:
            routes += [_Route(base_url, "", m, False) for m in _names(models)]
    return sorted(routes, key=lambda r: r.model in _LAST_RESORT and not r.primary)


def _body(payload: dict, route: _Route) -> dict:
    """The request for this model, fitted to what its service accepts."""
    body = {**payload, "model": route.model}
    if "api.clod.io" in route.base_url:  # the free plan refuses longer answers
        body["max_tokens"] = 2000
    if "Qwen-SEA-LION" in route.model:  # its thinking can leave the answer empty
        body["chat_template_kwargs"] = {"enable_thinking": False}
    if route.model == "stealth/glyph-cluster":  # refuses JSON mode with HTTP 400
        body.pop("response_format", None)
    return body


def _cool_down(route: _Route, response: requests.Response | None) -> None:
    status = 0 if response is None else response.status_code
    if status == 429:
        try:
            wait = float(response.headers.get("Retry-After", ""))
        except ValueError:
            # A used-up daily limit looks like a short one, so rest longer each
            # time, but never so long that waiting is no longer worth it.
            key = (route.base_url, route.model)
            _refusals[key] = _refusals.get(key, 0) + 1
            wait = min(_MAX_BACKOFF_S * 2 ** (_refusals[key] - 1), _WORTH_WAITING_S)
    elif status in (401, 402, 403, 404):  # bad key or removed model
        wait = _BROKEN_S
    else:  # unreachable, server error, or a request it could not handle
        wait = _WORTH_WAITING_S
    _cooling_until[(route.base_url, route.model)] = time.monotonic() + max(wait, 0.0)
    logger.warning(
        "Model %s set aside for %.0fs (status %s)", route.model, wait, status
    )


def _ready_at(route: _Route) -> float:
    return _cooling_until.get((route.base_url, route.model), 0.0)


def _turns(route: _Route) -> int:
    start = _HEAD_START if route.model in _TESTED_WELL else 0
    return _asked.get((route.base_url, route.model), start)


def _pick_route(
    routes: list[_Route], failed: frozenset[_Route] | set[_Route] = frozenset()
) -> _Route:
    """Return the first usable route, waiting briefly if none is usable yet.

    A route that already failed for this request waits until every other usable
    one has had its turn, so a short limit on the first models can't keep the
    later ones from ever being tried.
    """
    now = time.monotonic()
    ready = [route for route in routes if _ready_at(route) <= now]
    if ready:
        return next((route for route in ready if route not in failed), ready[0])
    soonest = min(routes, key=_ready_at)
    wait = _ready_at(soonest) - now
    if wait > _WORTH_WAITING_S:
        raise LLMQuotaExceeded(QUOTA_MESSAGE)
    time.sleep(min(wait, _MAX_BACKOFF_S))
    return soonest


def _backup_ready(routes: list[_Route]) -> bool:
    """Whether a model other than the main one can be tried right now."""
    now = time.monotonic()
    return any(not r.primary and _ready_at(r) <= now for r in routes)


def _backoff_seconds(response: requests.Response, attempt: int) -> float:
    try:
        wait = float(response.headers.get("Retry-After", ""))
    except ValueError:
        wait = 2.0 ** attempt
    return min(max(wait, 0.0), _MAX_BACKOFF_S)


# (host, model) that gave the last answer to the code running now
_answered: ContextVar[tuple[str, str] | None] = ContextVar("answered", default=None)


def last_answered() -> tuple[str, str] | None:
    return _answered.get()


# request id -> (model asked, clock time), while its answer is awaited
_in_flight: dict[str, tuple[_Route, float]] = {}


def running() -> list[dict]:
    """The models being waited for right now, the latest asked first."""
    return [
        {
            "host": urlparse(route.base_url).hostname or "",
            "model": route.model,
            "since": since,
        }
        for route, since in sorted(_in_flight.values(), key=lambda p: -p[1])
    ]


def route_states() -> list[dict]:
    """Every configured model and how long it is still resting."""
    now = time.monotonic()
    return [
        {
            "host": urlparse(r.base_url).hostname or "",
            "model": r.model,
            "resting_seconds": max(0, round(_ready_at(r) - now)),
        }
        for r in _routes()
    ]


def _report(
    route: _Route,
    request_id: str,
    started: float,
    response: requests.Response | None,
    error: Exception | None,
) -> None:
    """Tell on_call about one attempt. Must never break the request itself."""
    if on_call is None:
        return
    try:
        answered_by = limit = remaining = None
        status = 0
        if response is not None:
            status = response.status_code
            limit = response.headers.get("x-ratelimit-limit-requests")
            remaining = response.headers.get("x-ratelimit-remaining-requests")
            if 200 <= status < 300:
                answered_by = response.json().get("model")
        on_call(
            {
                "request": request_id,
                "host": urlparse(route.base_url).hostname or "",
                "model": route.model,
                "status": status,
                "timed_out": isinstance(error, requests.exceptions.Timeout),
                "seconds": round(time.monotonic() - started, 2),
                "limit": limit,
                "remaining": remaining,
                "answered_by": answered_by,
            }
        )
    except Exception:
        logger.warning("Could not record a model call", exc_info=True)


def llm_chat(
    prompt: str, schema: dict | None = None, images: list[str] | None = None
) -> str:
    routes = _routes()
    if not routes:
        raise LLMUnavailable(
            "LLM_API_KEY is not set. Get a free key from your provider "
            "(default: https://console.groq.com/keys) and add it to .env"
        )

    content: str | list[dict] = prompt
    if images:
        content = [{"type": "text", "text": prompt}]
        for image_b64 in images:
            content.append(
                {
                    "type": "image_url",
                    "image_url": {"url": f"data:image/png;base64,{image_b64}"},
                }
            )

    payload = {
        "messages": [{"role": "user", "content": content}],
        "temperature": 0,
    }
    if schema is not None:
        payload["response_format"] = {"type": "json_object"}

    attempt = 1
    set_aside = 0
    failed: set[_Route] = set()
    request_id = uuid.uuid4().hex[:8]
    give_up_at = time.monotonic() + _MAX_REQUEST_S
    while True:
        if SPREAD_CALLS:
            routes = sorted(routes, key=_turns)  # ties keep the fixed order
        route = _pick_route(routes, failed)
        if SPREAD_CALLS:
            _asked[(route.base_url, route.model)] = _turns(route) + 1
        started = time.monotonic()
        _in_flight[request_id] = (route, time.time())
        try:
            response = requests.post(
                f"{route.base_url}/chat/completions",
                headers=(
                    {"Authorization": f"Bearer {route.api_key}"}
                    if route.api_key
                    else {}
                ),
                json=_body(payload, route),
                timeout=_timeout(),
            )
        except requests.exceptions.RequestException as e:
            _report(route, request_id, started, None, e)
            silent = isinstance(
                e, (requests.exceptions.ConnectionError, requests.exceptions.Timeout)
            )
            if route.primary and not (silent and _backup_ready(routes)):
                if isinstance(e, requests.exceptions.ConnectionError):
                    raise LLMUnavailable(f"Can't reach {route.base_url}: {e}") from e
                raise LLMError(f"LLM request failed: {e}") from e
            response = None
        else:
            _report(route, request_id, started, response, None)
        finally:
            _in_flight.pop(request_id, None)

        status = 0 if response is None else response.status_code
        if 200 <= status < 300:
            _refusals.pop((route.base_url, route.model), None)
            _answered.set((urlparse(route.base_url).hostname or "", route.model))
            break
        # A rate limit, a silent server or a busy one moves on to a backup that
        # is ready. Any other problem with the main model is reported. A backup
        # model that fails for any reason is skipped.
        hand_over = status in (0, 429) or (
            status in _RETRY_STATUSES and _backup_ready(routes)
        )
        if route.primary and not hand_over:
            if status in (401, 403):
                raise LLMUnavailable(
                    f"Provider rejected the API key ({status}). "
                    "Check LLM_API_KEY in .env."
                )
            if status in _RETRY_STATUSES and attempt < LLM_MAX_ATTEMPTS:
                time.sleep(_backoff_seconds(response, attempt))
                attempt += 1
                continue
            raise LLMError(f"LLM request failed: HTTP {status}")

        _cool_down(route, response)
        failed.add(route)
        set_aside += 1
        tried_enough = set_aside >= len(routes) + LLM_MAX_ATTEMPTS - 1
        if tried_enough or time.monotonic() >= give_up_at:
            raise LLMQuotaExceeded(QUOTA_MESSAGE)

    try:
        text = response.json()["choices"][0]["message"]["content"]
    except (ValueError, KeyError, IndexError, TypeError) as e:
        raise LLMError(f"Unexpected response shape: {e}") from e
    if not isinstance(text, str):
        raise LLMError("Unexpected response shape: no text content")
    return text


def llm_json(prompt: str, schema: dict, images: list[str] | None = None) -> dict:
    raw = llm_chat(prompt, schema, images).strip()
    if raw.startswith("```"):  # some models wrap the JSON in a code fence
        raw = raw.partition("\n")[2].rpartition("```")[0]
    try:
        return json.loads(raw)
    except json.JSONDecodeError as e:
        raise LLMError(f"Model returned invalid JSON: {e}") from e
