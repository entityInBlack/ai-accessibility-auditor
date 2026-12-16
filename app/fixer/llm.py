import json
import logging
import os
import time
from pathlib import Path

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
_GROQ_FALLBACK_MODELS = "openai/gpt-oss-120b,openai/gpt-oss-20b"

LLM_MAX_ATTEMPTS = 3
_RETRY_STATUSES = {429, 500, 502, 503, 504}
_MAX_BACKOFF_S = 10
# A limit that clears sooner than this is worth waiting for.
_WORTH_WAITING_S = 60
QUOTA_MESSAGE = (
    "The AI provider's usage limit is used up on every configured model. "
    "Try again later."
)

logger = logging.getLogger("accesspilot")

# (base URL, model) -> time.monotonic() after which it may be tried again.
_cooling_until: dict[tuple[str, str], float] = {}

SUPPORTS_IMAGES = False


class LLMError(Exception):
    pass


class LLMUnavailable(LLMError):
    pass


class LLMQuotaExceeded(LLMError):
    """Every configured model is rate limited."""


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


def _models(base_url: str) -> list[str]:
    """The main model first, then the ones to switch to when it is rate limited."""
    default = _GROQ_FALLBACK_MODELS if base_url == _DEFAULT_BASE_URL else ""
    fallbacks = _setting("LLM_FALLBACK_MODELS", default)
    if fallbacks.strip().lower() == "none":
        fallbacks = ""
    names = [_model()] + [name.strip() for name in fallbacks.split(",")]
    return list(dict.fromkeys(name for name in names if name))


def _cool_down(base_url: str, model: str, response: requests.Response) -> None:
    try:
        wait = float(response.headers.get("Retry-After", ""))
    except ValueError:
        wait = _MAX_BACKOFF_S
    _cooling_until[(base_url, model)] = time.monotonic() + max(wait, 0.0)
    logger.warning("Model %s is rate limited for %.0fs", model, wait)


def _pick_model(base_url: str, models: list[str]) -> str:
    """Return the first model that is not rate limited, waiting briefly if all are."""
    now = time.monotonic()
    for model in models:
        if _cooling_until.get((base_url, model), 0.0) <= now:
            return model
    soonest = min(models, key=lambda m: _cooling_until[(base_url, m)])
    wait = _cooling_until[(base_url, soonest)] - now
    if wait > _WORTH_WAITING_S:
        raise LLMQuotaExceeded(QUOTA_MESSAGE)
    time.sleep(min(wait, _MAX_BACKOFF_S))
    return soonest


def _backoff_seconds(response: requests.Response, attempt: int) -> float:
    try:
        wait = float(response.headers.get("Retry-After", ""))
    except ValueError:
        wait = 2.0 ** attempt
    return min(max(wait, 0.0), _MAX_BACKOFF_S)


def llm_chat(
    prompt: str, schema: dict | None = None, images: list[str] | None = None
) -> str:
    api_key = _api_key()
    if not api_key:
        raise LLMUnavailable(
            "LLM_API_KEY is not set. Get a free key from your provider "
            "(default: https://console.groq.com/keys) and add it to .env"
        )

    base_url = _base_url()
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

    models = _models(base_url)
    attempt = 1
    rate_limited = 0
    while True:
        model = _pick_model(base_url, models)
        payload["model"] = model
        try:
            response = requests.post(
                f"{base_url}/chat/completions",
                headers={"Authorization": f"Bearer {api_key}"},
                json=payload,
                timeout=_timeout(),
            )
            if response.status_code in (401, 403):
                raise LLMUnavailable(
                    f"Provider rejected the API key ({response.status_code}). "
                    "Check LLM_API_KEY in .env."
                )
            if response.status_code == 429:
                _cool_down(base_url, model, response)
                rate_limited += 1
                if rate_limited >= len(models) + LLM_MAX_ATTEMPTS - 1:
                    raise LLMQuotaExceeded(QUOTA_MESSAGE)
                continue
            if response.status_code in _RETRY_STATUSES and attempt < LLM_MAX_ATTEMPTS:
                time.sleep(_backoff_seconds(response, attempt))
                attempt += 1
                continue
            response.raise_for_status()
            break
        except requests.exceptions.ConnectionError as e:
            raise LLMUnavailable(f"Can't reach {base_url}: {e}") from e
        except requests.exceptions.RequestException as e:
            raise LLMError(f"LLM request failed: {e}") from e

    try:
        return response.json()["choices"][0]["message"]["content"]
    except (ValueError, KeyError, IndexError) as e:
        raise LLMError(f"Unexpected response shape: {e}") from e


def llm_json(prompt: str, schema: dict, images: list[str] | None = None) -> dict:
    raw = llm_chat(prompt, schema, images)
    try:
        return json.loads(raw)
    except json.JSONDecodeError as e:
        raise LLMError(f"Model returned invalid JSON: {e}") from e
