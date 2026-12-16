# ফ্রি AI model ইন্টিগ্রেশন গাইড (অটো-সুইচ সহ)

যে কোনো প্রজেক্টে একাধিক ফ্রি AI API একসাথে লাগানোর রেফারেন্স। একটার সীমা শেষ হলে অ্যাপ নিজে থেকে পরেরটায় যায়।

**যাচাইয়ের তারিখ: ১৭ ডিসেম্বর ২০২৬।** ফ্রি সীমা ও model তালিকা প্রায়ই বদলায়। কোনো কাজে ভরসা করার আগে provider-এর পেজ আবার দেখে নিন।

## চিহ্নের মানে

| চিহ্ন | মানে |
|---|---|
| ✅ | আসল key দিয়ে এই দিনে পরীক্ষা করা |
| 📄 | provider-এর অফিসিয়াল পেজ বা পাবলিক model তালিকা থেকে নেওয়া, key দিয়ে পরীক্ষা হয়নি |
| ⚠️ | থার্ড-পার্টি সূত্র বা অনুমান, ভরসা করার আগে যাচাই করুন |

---

## ১. এক নজরে: কোন provider নেওয়া যায়

| Provider | ফ্রি সীমা | কার্ড লাগে? | ডেটা দিয়ে training? | Production-এ চলে? | প্রধান সুবিধা |
|---|---|---|---|---|---|
| **Groq** ✅ | প্রতি model: ১০/মিনিট, ১০০/দিন, ৮K token/মিনিট, ২০০K token/দিন | পেজে বলা নেই ⚠️ | ডিফল্টে ডেটা রাখে না 📄 | বাধা উল্লেখ নেই | খুব দ্রুত |
| **Google Gemini** 📄 | সংখ্যা প্রকাশ করে না; AI Studio-তে দেখা যায় | পেজে বলা নেই | **হ্যাঁ** 📄 | বাধা উল্লেখ নেই | শক্তিশালী ও বড় model |
| **OpenRouter** 📄 | ২০/মিনিট, **সব ফ্রি model মিলিয়ে** ৫০/দিন ($১০ কিনলে ১০০০/দিন) | না ⚠️ | model-এর মালিক ভেদে ভিন্ন 📄 | বাধা উল্লেখ নেই | এক key-তে অনেক model, লম্বা context |
| **Cloudflare Workers AI** 📄 | পুরো অ্যাকাউন্টে দিনে ১০,০০০ Neuron, ০০:০০ UTC-তে রিসেট | পেজে বলা নেই | পেজে বলা নেই | বাধা উল্লেখ নেই | অনেক ওপেন model |
| **SambaNova** 📄 | প্রতি model: ২০/মিনিট, ২০/দিন, ২০০K token/দিন | না (কার্ড যোগ করলে অন্য tier) | পেজে বলা নেই | **না** 📄 | বাড়তি ব্যাকআপ |
| **Z.AI (GLM Flash)** 📄 | GLM Flash model ফ্রি দামে; সীমা প্রকাশ করে না | পেজে বলা নেই | পেজে বলা নেই | বাধা উল্লেখ নেই | GLM model |
| **NVIDIA build** 📄 | সংখ্যা প্রকাশ করে না (⚠️ প্রায় ৪০/মিনিট) | পেজে বলা নেই | পেজে বলা নেই | **না**, শুধু prototype/test 📄 | অনেক model |
| **Ollama (নিজের PC)** 📄 | কোনো সীমা নেই | না | ডেটা বাইরে যায় না | হ্যাঁ, নিজের সার্ভারে | পুরো private ও অফলাইন |

### যেগুলো "ফ্রি" বলে শোনা যায়, কিন্তু এখন ধরবেন না

| Provider | কেন |
|---|---|
| Mistral | ফ্রি মোডে API ব্যবহার নেই, request `402` দেয় 📄 |
| Cerebras | ফ্রি tier নয়; পেমেন্ট কার্ড যোগ করলে $৫ এর ট্রায়াল, ৩০ দিনে শেষ 📄 |
| Hugging Face | ফ্রি ইউজারের মাসিক credit "None" 📄 |
| Cohere | ট্রায়াল key মাসে ১০০০ call, commercial/production-এ নিষেধ 📄 |
| GitHub Models | ৩০ জুলাই ২০২৬ থেকে বন্ধ 📄 |

---

## ২. Model তালিকা

### Groq ✅
Base URL `https://api.groq.com/openai/v1` · key: <https://console.groq.com/keys>

| Model ID | কী কাজ | সীমা (মিনিট/দিন, token/মিনিট) | মাপা গতি* | মন্তব্য |
|---|---|---|---|---|
| `openai/gpt-oss-120b` ✅ | সাধারণ কাজ, কোড, reasoning | ১০/১০০, ৮K | মাপা যায়নি (কোটা শেষ ছিল) | Groq-এর এই তালিকায় সবচেয়ে বড় |
| `openai/gpt-oss-20b` ✅ | সাধারণ কাজ | ১০/১০০, ৮K | ০.৫০ সে. | ১২০b-এর ছোট সংস্করণ |
| `qwen/qwen3.8-27b` ✅ | সাধারণ কাজ, কোড | ১০/১০০, ৮K | ০.২১ সে. | আমাদের fix পরীক্ষায় সঠিক উত্তর দিয়েছে |
| `allam-2-7b` ✅ | আরবি/ইংরেজি ছোট কাজ | ১০০/দিন, ৬K | ০.১৯ সে. | ছোট model, কোড ফিক্সে ব্যবহার করবেন না |
| `openai/gpt-oss-safeguard-20b` 📄 | কনটেন্ট সেফটি যাচাই | ৩/১০০, ২K | | chat model হিসেবে নয় |
| `meta-llama/llama-prompt-guard-2-86m`, `-22m` 📄 | prompt injection ধরা | ১০/১০০, ১৫K | | classifier |
| `whisper-large-v3`, `-turbo` 📄 | কথা থেকে লেখা | ১০/১০০ | | অডিও |
| `canopylabs/orpheus-v1-english`, `-arabic-saudi` 📄 | লেখা থেকে কথা | ১০/১০০ | | অডিও |

\* ছোট JSON প্রশ্নে ৩টা request-এর গড়, বাংলাদেশের এই PC থেকে। বড় কাজে সময় বেশি লাগবে।

### Google Gemini 📄
Base URL `https://generativelanguage.googleapis.com/v1beta/openai` · key: <https://aistudio.google.com/apikey>

| Model ID | কী কাজ | মন্তব্য |
|---|---|---|
| `gemini-3.8-flash` | সাধারণ কাজ, কোড | ⚠️ থার্ড-পার্টি হিসাবে ৫/মিনিট, ২০/দিন |
| `gemini-3.6-flash` | সাধারণ কাজ | ফ্রি দামে তালিকাভুক্ত |
| `gemini-4-hydrogen` | সাধারণ কাজ | ফ্রি দামে তালিকাভুক্ত |
| `gemini-decision-2` | বিশেষ কাজ | ২০০/মিনিট, ১০,০০০/দিন |
| `gemini-transcribe-1` | কথা থেকে লেখা | ৩০/মিনিট, ৩০০/দিন |
| `gemini-4-live` | লাইভ ভয়েস | ৬৫K token/মিনিট |

**সতর্কতা:** ফ্রি tier-এ পাঠানো ডেটা Google তাদের প্রোডাক্ট উন্নত করতে ব্যবহার করে। গোপন বা গ্রাহকের ডেটা পাঠাবেন না।

### OpenRouter 📄
Base URL `https://openrouter.ai/api/v1` · key: <https://openrouter.ai/settings/keys>

`:free` দিয়ে শেষ হওয়া model-গুলো ফ্রি। এই দিনের পাবলিক API তালিকা:

| Model ID | Context | JSON মোড |
|---|---|---|
| `z-ai/glm-5.3:free` | ১০ লাখ+ | আছে |
| `google/gemma-4-31b-it:free` | ২৬২K | আছে |
| `google/gemma-4-26b-a4b-it:free` | ২৬২K | আছে |
| `nvidia/nemotron-3.5-super-vl:free` | ১০ লাখ | আছে |
| `recursive/flint-v1.1:free` | ২৬২K | আছে |
| `liquid/lfm-3-1.7b:free` | ২৬২K | আছে (খুব ছোট model) |
| `nvidia/nemotron-3-ultra-550b-a55b:free` | ১০ লাখ | নেই |
| `nvidia/nemotron-3.5-lightning:free` | ১০ লাখ | নেই |
| `nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free` | ২৫৬K | নেই |
| `scaledown/toolcall:free` | ১০ লাখ | নেই (tool call-এর জন্য) |
| `scaledown/toolcall-fast:free` | ১০০K | নেই (tool call-এর জন্য) |

`~z-ai/glm-latest:free` ও `~recursive/flint-latest:free` হলো সর্বশেষ সংস্করণের alias।

সর্বশেষ তালিকা দেখার কমান্ড (key লাগে না):

```powershell
(Invoke-RestMethod https://openrouter.ai/api/v1/models).data.id | Select-String ':free'
```

**মনে রাখবেন:** ৫০/দিন সীমা model প্রতি নয়, পুরো অ্যাকাউন্টের। OpenRouter-এর ভেতরে model বদলে কোটা বাড়ে না, শুধু কোনো model ব্যস্ত থাকলে কাজ চলে।

### Cloudflare Workers AI 📄
Base URL `https://api.cloudflare.com/client/v4/accounts/{account_id}/ai/v1` · Account ID আর API token দুটোই লাগে (<https://dash.cloudflare.com> → Workers AI → REST API)

| Model ID | কী কাজ |
|---|---|
| `@cf/openai/gpt-oss-120b`, `@cf/openai/gpt-oss-20b` | সাধারণ কাজ |
| `@cf/qwen/qwen3.8-27b`, `@cf/qwen/qwen3-30b-a3b-fp8` | সাধারণ কাজ, কোড |
| `@cf/meta/llama-3.3-70b-instruct-fp8-fast`, `@cf/meta/llama-4-scout-17b-16e-instruct` | সাধারণ কাজ |
| `@cf/google/gemma-4-26b-a4b-it` | সাধারণ কাজ |
| `@cf/zai-org/glm-4.7-flash` | সাধারণ কাজ |
| `@cf/mistralai/mistral-small-3.1-24b-instruct` | সাধারণ কাজ |

Kimi, GLM-5.x আর DeepSeek V4 model-গুলোতে পেমেন্ট লাগে। ১০,০০০ Neuron সব model মিলিয়ে; বড় model বেশি Neuron খরচ করে।

### SambaNova 📄
Base URL `https://api.sambanova.ai/v1` · key: <https://cloud.sambanova.ai>

ফ্রি tier: `gpt-oss-120b`, `gemma-4-31B-it` (প্রতিটা ২০ request/দিন)।

### Z.AI 📄
Base URL `https://api.z.ai/api/paas/v4` · key: <https://z.ai>

ফ্রি দামে: GLM-4.7-Flash, GLM-4.5-Flash, GLM-4.6V-Flash (ছবি বোঝে)। API-তে ID ছোট হাতের অক্ষরে, যেমন `glm-4.7-flash` ⚠️।

### NVIDIA build 📄
Base URL `https://integrate.api.nvidia.com/v1` · key: <https://build.nvidia.com>

পাবলিক তালিকা থেকে কয়েকটা: `z-ai/glm-5.3-flash`, `nvidia/nemotron-3.5-lightning-30b-a3b`, `nvidia/nemotron-3.5-super-vl-120b-a12b`, `nvidia/nemotron-3-ultra-550b-a55b`, `minimaxai/minimax-m3.1-flash`, `moonshotai/kimi-k3.1-pro`। কোনটা ফ্রি endpoint-এ চলে তা অ্যাকাউন্টে দেখে নিন। শুধু prototype ও testing-এর অনুমতি।

### Ollama (নিজের কম্পিউটারে) 📄
Base URL `http://localhost:11434/v1` · key যে কোনো লেখা। সীমা নেই, তবে গতি আর model-এর আকার আপনার PC-র ওপর। Render-এর ফ্রি সার্ভারে (৫১২ MB) চলবে না।

---

## ৩. দিনে মোট কতটা কাজ করা যাবে

| উৎস | আনুমানিক ফ্রি request/দিন |
|---|---|
| Groq (৩টা model × ১০০) | ৩০০ |
| OpenRouter | ৫০ |
| SambaNova (২টা × ২০) | ৪০ |
| Gemini, Cloudflare, Z.AI, NVIDIA | প্রকাশিত request সংখ্যা নেই, বাড়তি |

তাই অন্তত **প্রায় ৩৯০ request/দিন**, সাথে বাকিগুলো যা দেয়। দুটো সীমাবদ্ধতা:

1. **সুইচ করলে কোটা বাড়ে, একটা request বড় হয় না।** Groq-এ মিনিটে ৮K token। বড় ডকুমেন্ট টুকরো করে পাঠাতে হবে। Groq-এ দিনে প্রতি model ২০০K token-এর সীমাও আছে।
2. **একই provider-এ একাধিক অ্যাকাউন্ট খুলে সীমা বাড়াবেন না।** সাধারণত এটা শর্তবিরোধী, অ্যাকাউন্ট বন্ধ হতে পারে।

---

## ৪. অটো-সুইচ কীভাবে কাজ করে

```mermaid
flowchart TD
    A[AI request] --> B{তালিকায় এমন model আছে<br/>যেটা বিশ্রামে নেই?}
    B -- হ্যাঁ --> C[সেই model-এ পাঠাও]
    C --> D{উত্তর?}
    D -- সফল --> E[উত্তর ফেরত]
    D -- 429 সীমা শেষ --> F[Retry-After সময় বিশ্রাম]
    D -- 401/402/403/404 --> G[১ ঘণ্টা বিশ্রাম]
    D -- অন্য error বা নেটওয়ার্ক --> H[৬০ সেকেন্ড বিশ্রাম]
    F --> B
    G --> B
    H --> B
    B -- না --> I[পরিষ্কার করে জানাও:<br/>কোটা শেষ]
```

নিয়মগুলো:
- **সীমা শেষ হলে অপেক্ষা না করে** সাথে সাথে পরের model।
- **শেষ হওয়া model মনে রাখা হয়**, তাই প্রতিবার ব্যর্থ request পাঠিয়ে সময় নষ্ট হয় না।
- **ব্যাকআপ কোনোভাবে ব্যর্থ হলেও** কাজ থামে না, পরেরটায় যায়।
- বিশ্রামের হিসাব মেমরিতে থাকে; সার্ভার রিস্টার্ট হলে আবার প্রথম থেকে শুরু।

---

## ৫. অন্য প্রজেক্টে লাগানোর পদ্ধতি (Python)

**ধাপ ১:** নিচের কোডটা `free_llm.py` নামে সেভ করুন। শুধু `requests` লাগে (`pip install requests`)।

```python
"""Call free LLM APIs and switch automatically when one runs out."""
import logging
import os
import time

import requests

# (key variable, base URL, models). Tried top to bottom; a provider without a
# key is skipped. Edit this list to change the order or the models.
PROVIDERS = [
    ("GROQ_API_KEY", "https://api.groq.com/openai/v1",
     ["openai/gpt-oss-120b", "openai/gpt-oss-20b", "qwen/qwen3.8-27b"]),
    ("GEMINI_API_KEY", "https://generativelanguage.googleapis.com/v1beta/openai",
     ["gemini-3.8-flash", "gemini-3.6-flash", "gemini-4-hydrogen"]),
    ("OPENROUTER_API_KEY", "https://openrouter.ai/api/v1",
     ["z-ai/glm-5.3:free", "google/gemma-4-31b-it:free",
      "nvidia/nemotron-3.5-super-vl:free"]),
    ("CLOUDFLARE_API_TOKEN",
     "https://api.cloudflare.com/client/v4/accounts/{CLOUDFLARE_ACCOUNT_ID}/ai/v1",
     ["@cf/openai/gpt-oss-120b", "@cf/openai/gpt-oss-20b", "@cf/qwen/qwen3.8-27b"]),
    ("SAMBANOVA_API_KEY", "https://api.sambanova.ai/v1",
     ["gpt-oss-120b", "gemma-4-31B-it"]),
    ("ZAI_API_KEY", "https://api.z.ai/api/paas/v4",
     ["glm-4.7-flash", "glm-4.5-flash"]),
    # NVIDIA allows prototyping and testing only, not production.
    ("NVIDIA_API_KEY", "https://integrate.api.nvidia.com/v1",
     ["z-ai/glm-5.3-flash", "nvidia/nemotron-3.5-lightning-30b-a3b"]),
]

log = logging.getLogger("free_llm")
_resting_until: dict = {}  # (base URL, model) -> time.monotonic()


class AllModelsUnavailable(Exception):
    """No configured model could answer."""

    def __init__(self, message: str, retry_in: float = 0.0):
        super().__init__(message)
        self.retry_in = retry_in  # seconds until the first model is free again


def _routes():
    for key_name, base_url, models in PROVIDERS:
        key = os.environ.get(key_name)
        if not key:
            continue
        if "{CLOUDFLARE_ACCOUNT_ID}" in base_url:
            account = os.environ.get("CLOUDFLARE_ACCOUNT_ID")
            if not account:
                continue
            base_url = base_url.format(CLOUDFLARE_ACCOUNT_ID=account)
        for model in models:
            yield base_url, key, model


def _rest_seconds(response) -> float:
    if response is None:
        return 60.0
    if response.status_code == 429:
        try:
            return float(response.headers.get("Retry-After", ""))
        except ValueError:
            return 60.0
    if response.status_code in (401, 402, 403, 404):
        return 3600.0
    return 60.0


def chat(messages: list, json_mode: bool = False, timeout: int = 60):
    """Return (answer text, model that answered)."""
    routes = list(_routes())
    if not routes:
        raise AllModelsUnavailable("No provider API key is set.")

    for base_url, key, model in routes:
        if _resting_until.get((base_url, model), 0.0) > time.monotonic():
            continue
        body = {"model": model, "messages": messages, "temperature": 0}
        if json_mode:
            body["response_format"] = {"type": "json_object"}
        response = None
        try:
            response = requests.post(
                f"{base_url}/chat/completions",
                headers={"Authorization": f"Bearer {key}"},
                json=body,
                timeout=timeout,
            )
            if response.ok:
                text = response.json()["choices"][0]["message"]["content"]
                if isinstance(text, str) and text:
                    return text, model
        except (requests.RequestException, ValueError, KeyError, IndexError, TypeError):
            pass

        status = getattr(response, "status_code", "no response")
        wait = _rest_seconds(response)
        _resting_until[(base_url, model)] = time.monotonic() + wait
        log.warning("%s set aside for %.0fs (%s)", model, wait, status)

    now = time.monotonic()
    waits = [_resting_until.get((b, m), 0.0) - now for b, _, m in routes]
    raise AllModelsUnavailable(
        "Every configured model is used up or failing.", max(0.0, min(waits))
    )
```

**ধাপ ২:** `.env` ফাইলে যেগুলোর key আছে শুধু সেগুলো দিন। `.env` অবশ্যই `.gitignore`-এ রাখুন।

```
GROQ_API_KEY=
GEMINI_API_KEY=
OPENROUTER_API_KEY=
CLOUDFLARE_ACCOUNT_ID=
CLOUDFLARE_API_TOKEN=
SAMBANOVA_API_KEY=
ZAI_API_KEY=
NVIDIA_API_KEY=
```

**ধাপ ৩:** ব্যবহার করুন।

```python
from dotenv import load_dotenv   # pip install python-dotenv
load_dotenv()

from free_llm import AllModelsUnavailable, chat

try:
    answer, model = chat([{"role": "user", "content": "Say hello in Bengali"}])
    print(model, "->", answer)
except AllModelsUnavailable as e:
    print(f"AI is busy, try again in {e.retry_in:.0f} seconds")
```

**JSON চাইলে:** `chat(messages, json_mode=True)` দিন আর prompt-এ "Respond as JSON" লিখুন। কিছু model JSON-কে ` ``` ` দিয়ে মুড়ে দেয়, parse করার আগে সেটা ছেঁটে নিন।

### অন্য ভাষায় (JavaScript ইত্যাদি)
সব provider OpenAI-এর মতো `POST {base_url}/chat/completions` নেয়। তাই একই যুক্তি: model-এর তালিকা, ব্যর্থ হলে বিশ্রামের সময় একটা map-এ রাখা, আর loop করে পরেরটায় যাওয়া।

### AI agent দিয়ে লাগাতে চাইলে
এই ফাইলটা দিয়ে বলুন: "এই গাইডের ৫ নম্বর অংশ অনুযায়ী আমার প্রজেক্টে অটো-সুইচ AI client যোগ করো, আর নকল 429 দিয়ে টেস্ট লেখো।"

---

## ৬. এই প্রজেক্টে (AccessPilot) কীভাবে চালু করবেন

অটো-সুইচ [app/fixer/llm.py](app/fixer/llm.py)-তে আগে থেকেই আছে। ক্রম:

1. `LLM_MODEL` (প্রধান model)
2. `LLM_FALLBACK_MODELS` (Groq হলে ডিফল্টে `gpt-oss-120b`, `gpt-oss-20b`, `qwen3.8-27b`)
3. Gemini → OpenRouter → Cloudflare → SambaNova → Z.AI → NVIDIA, **যেটার key দেওয়া আছে শুধু সেটা**

নতুন provider চালু করতে শুধু key যোগ করুন:
- **লোকালে:** `.env` ফাইলে
- **Render-এ:** Service → **Environment** → Add Environment Variable

| Variable | Provider |
|---|---|
| `GEMINI_API_KEY` | Google |
| `OPENROUTER_API_KEY` | OpenRouter |
| `CLOUDFLARE_ACCOUNT_ID` + `CLOUDFLARE_API_TOKEN` | Cloudflare |
| `SAMBANOVA_API_KEY` | SambaNova |
| `ZAI_API_KEY` | Z.AI |
| `NVIDIA_API_KEY` | NVIDIA |

model তালিকা বদলাতে `GEMINI_MODELS`, `OPENROUTER_MODELS` ইত্যাদি (কমা দিয়ে)।

**পরামর্শ:** প্রথমে Gemini আর OpenRouter-এর key নিন। বেশি লাভ হবে, আর প্রতিটা নতুন key যোগের পর একটা স্ক্যান চালিয়ে Render-এর **Logs**-এ `set aside` লেখা খুঁজুন। কোনো model `status 401` বা `404` দেখালে key বা model ID ঠিক নেই।

**গোপনীয়তা:** স্ক্যান করা পেজের HTML-এর অংশ AI provider-এর কাছে যায়। গোপন বা অভ্যন্তরীণ সাইট স্ক্যান করলে Gemini ও অজানা নীতির provider-এর key দেবেন না।

---

## সূত্র

- Groq: [সীমা](https://console.groq.com/docs/rate-limits), [ডেটা নীতি](https://console.groq.com/docs/your-data)
- Google: [OpenAI compatibility](https://ai.google.dev/gemini-api/docs/openai), [সীমা](https://ai.google.dev/gemini-api/docs/rate-limits), [দাম](https://ai.google.dev/gemini-api/docs/pricing)
- OpenRouter: [সীমা](https://openrouter.ai/docs/api-reference/limits), [privacy](https://openrouter.ai/docs/features/privacy-and-logging), [model তালিকা](https://openrouter.ai/api/v1/models)
- Cloudflare: [দাম](https://developers.cloudflare.com/workers-ai/platform/pricing/), [OpenAI compatibility](https://developers.cloudflare.com/workers-ai/configuration/open-ai-compatibility/)
- [SambaNova সীমা](https://docs.sambanova.ai/docs/en/models/rate-limits) · [Z.AI দাম](https://docs.z.ai/guides/overview/pricing) · [NVIDIA FAQ](https://docs.api.nvidia.com/nim/docs/product) · [Ollama](https://docs.ollama.com/openai)
- বাদ দেওয়াগুলো: [Mistral](https://docs.mistral.ai/deployment/ai-studio/tier/) · [Cerebras](https://inference-docs.cerebras.ai/support/rate-limits) · [Hugging Face](https://huggingface.co/docs/inference-providers/pricing) · [Cohere](https://docs.cohere.com/docs/rate-limits) · [GitHub Models](https://github.blog/changelog/2026-07-01-github-models-is-being-fully-retired-on-july-30-2026/)
- ⚠️ চিহ্নিত Gemini সংখ্যা থার্ড-পার্টি থেকে: [infro.io](https://infro.io/blog/gemini-api-rate-limits-and-free-tier-by-model-read-26-nov-2026)
