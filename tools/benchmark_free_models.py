"""Compare free LLM models on a few small tasks with checkable answers.

    python tools/benchmark_free_models.py

Services that need no key always run. The others run when their key is in the
environment or in .env. Only the made-up prompts below are sent.
"""
import json
import os
import statistics
import sys
import time
from concurrent.futures import ThreadPoolExecutor

import requests

try:
    from dotenv import load_dotenv

    load_dotenv()
except ImportError:
    pass

OUTPUT = sys.argv[1] if len(sys.argv) > 1 else "benchmark_results.json"

# (name, key variable or None, base URL, seconds between calls to one model, models)
PROVIDERS = [
    ("Groq", "GROQ_API_KEY", "https://api.groq.com/openai/v1", 9,
     ["openai/gpt-oss-120b", "openai/gpt-oss-20b", "qwen/qwen3.8-27b", "allam-2-7b"]),
    ("Kilo (no key)", None, "https://api.kilo.ai/api/gateway", 5,
     ["nvidia/nemotron-3.5-super-vl:free", "kilo-auto/free", "openrouter/free",
      "z-ai/glm-5.3:free", "upstage/solar-mini-4-5-free", "recursive/flint-v1.1:free",
      "nvidia/nemotron-3.5-lightning:free", "nvidia/nemotron-3-ultra-550b-a55b:free",
      "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free"]),
    ("OVHcloud (no key)", None,
     "https://oai.endpoints.kepler.ai.cloud.ovh.net/v1", 32,
     ["gpt-oss-120b", "gpt-oss-20b", "Qwen3.8-27B", "Meta-Llama-3_3-70B-Instruct",
      "Mistral-Small-3.2-24B-Instruct-2506", "gemma-4-26b-a4b"]),
    ("Gemini", "GEMINI_API_KEY",
     "https://generativelanguage.googleapis.com/v1beta/openai", 15,
     ["gemini-3.8-flash", "gemini-3.6-flash", "gemini-4-hydrogen"]),
    ("OpenRouter", "OPENROUTER_API_KEY", "https://openrouter.ai/api/v1", 5,
     ["z-ai/glm-5.3:free", "google/gemma-4-31b-it:free",
      "nvidia/nemotron-3.5-super-vl:free"]),
    ("SambaNova", "SAMBANOVA_API_KEY", "https://api.sambanova.ai/v1", 5,
     ["gpt-oss-120b", "gemma-4-31B-it"]),
    ("Z.AI", "ZAI_API_KEY", "https://api.z.ai/api/paas/v4", 5,
     ["glm-4.7-flash", "glm-4.5-flash"]),
    ("NVIDIA", "NVIDIA_API_KEY", "https://integrate.api.nvidia.com/v1", 3,
     ["z-ai/glm-5.3-flash", "nvidia/nemotron-3.5-lightning-30b-a3b"]),
    ("Requesty", "REQUESTY_API_KEY", "https://router.requesty.ai/v1", 5,
     ["google/gemma-4-31b-it", "nvidia/nemotron-3-super-120b-a12b"]),
]

# (label, prompt, answer key, check)
TASKS = [
    ("aria-label",
     ('A link contains only a shopping cart icon and points to /cart. Give its '
     'aria-label. Reply as JSON {"value": "..."}'),
     "value", lambda v: "cart" in str(v).lower()),
    ("alt text",
     ('Fix this HTML for accessibility: <a href="/"><img src="logo.png"></a> . The '
     'image is the Acme company logo and the link goes to the home page. Reply as '
     'JSON {"html": "..."}'),
     "html", lambda v: "alt=" in str(v) and any(
         w in str(v).lower() for w in ("acme", "home"))),
    ("code fix",
     ('This Python function should add two numbers: def add(a, b): return a - b . '
     'Reply as JSON {"code": "the fixed function"}'),
     "code", lambda v: "a+b" in str(v).replace(" ", "")),
    ("arithmetic",
     ('Pens cost 40 taka for 3. What do 12 pens cost? Reply as JSON '
     '{"answer": number}'),
     "answer", lambda v: str(v).split(".")[0] == "160"),
    ("trick question",
     ('A bat and a ball cost 110 taka together. The bat costs 100 taka more than '
     'the ball. What does the ball cost? Reply as JSON {"answer": number}'),
     "answer", lambda v: str(v).split(".")[0] == "5"),
    ("Bengali",
     'বাংলাদেশের রাজধানীর নাম বাংলায় লেখো। Reply as JSON {"answer": "..."}',
     "answer", lambda v: "ঢাকা" in str(v)),
]


def ask(base_url, key, model, prompt):
    """Return (status, seconds, text, retry_after)."""
    headers = {"Authorization": f"Bearer {key}"} if key else {}
    body = {
        "model": model,
        "messages": [{"role": "user", "content": prompt}],
        "temperature": 0,
        "max_tokens": 1500,
        "response_format": {"type": "json_object"},
    }
    start = time.monotonic()
    try:
        r = requests.post(f"{base_url}/chat/completions", headers=headers,
                          json=body, timeout=90)
        seconds = time.monotonic() - start
        if r.status_code == 400:  # some models reject JSON mode
            del body["response_format"]
            start = time.monotonic()
            r = requests.post(f"{base_url}/chat/completions", headers=headers,
                              json=body, timeout=90)
            seconds = time.monotonic() - start
        if not r.ok:
            try:
                wait = float(r.headers.get("Retry-After", ""))
            except ValueError:
                wait = 30.0
            return r.status_code, seconds, "", wait
        text = r.json()["choices"][0]["message"]["content"] or ""
        return 200, seconds, text, 0.0
    except (requests.RequestException, ValueError, KeyError, IndexError, TypeError):
        return 0, time.monotonic() - start, "", 30.0


def parse(text):
    text = text.strip()
    if text.startswith("```"):
        text = text.partition("\n")[2].rpartition("```")[0]
    try:
        value = json.loads(text)
    except ValueError:
        return None
    return value if isinstance(value, dict) else None


def run_model(provider, key, base_url, gap, model):
    result = {"provider": provider, "model": model, "answered": 0, "correct": 0,
              "seconds": [], "errors": [], "wrong": []}
    failures_in_a_row = 0
    for label, prompt, field, check in TASKS:
        status, seconds, text, wait = ask(base_url, key, model, prompt)
        if status == 429 and wait <= 60:
            time.sleep(wait + 1)
            status, seconds, text, wait = ask(base_url, key, model, prompt)
        if status == 200:
            failures_in_a_row = 0
            result["answered"] += 1
            result["seconds"].append(seconds)
            data = parse(text)
            if data is not None and check(data.get(field, "")):
                result["correct"] += 1
            else:
                result["wrong"].append(label)
        else:
            failures_in_a_row += 1
            result["errors"].append(status)
            if failures_in_a_row == 2 or (status == 429 and wait > 60):
                break
        time.sleep(gap)
    times = result.pop("seconds")
    result["median_s"] = round(statistics.median(times), 2) if times else None
    print(f"{provider} | {model} | answered {result['answered']}/{len(TASKS)} | "
          f"correct {result['correct']} | median {result['median_s']}s | "
          f"errors {result['errors']} | wrong {result['wrong']}", flush=True)
    return result


def main():
    jobs = []
    for provider, key_name, base_url, gap, models in PROVIDERS:
        key = os.environ.get(key_name) if key_name else ""
        if key_name == "GROQ_API_KEY" and not key:
            key = os.environ.get("LLM_API_KEY")  # the name this project uses
        if key_name and not key:
            print(f"skipped {provider}: {key_name} is not set", flush=True)
            continue
        jobs += [(provider, key, base_url, gap, model) for model in models]
    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(lambda job: run_model(*job), jobs))
    with open(OUTPUT, "w", encoding="utf-8") as f:
        json.dump(results, f, ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
