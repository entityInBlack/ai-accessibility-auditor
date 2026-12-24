# ruff: noqa: FURB167, ISC004, BLE001
"""Tiered test of free LLM models (simple, medium, complex, hard), with elimination.

    python tools/benchmark_tiers.py [output.json] [--tier hard] [--from earlier.json]
                                    [--models a,b] [--providers Gemini,Z.AI] [--resume]

--resume keeps the answers already in output.json and only asks for what is missing.
Daily request limits are counted in request_usage.json (see DAILY_PER_MODEL below).

Rules (from taskleft.md, task 2):
- 5 tasks per tier. Pass: simple 4/5, medium 4/5, complex 3/5, hard 3/5.
- Each task runs once. If the score is the pass mark or one below it, every task
  runs 2 more times; a task is right when it is right in 2 of its 3 runs.
- Only models that passed a tier go to the next one.
- A wrong format (not the JSON asked for) counts as wrong and is counted apart.
- No key, quota used up, busy server or timeout = "incomplete", never a fail.
Only made-up prompts are sent.
"""
import hashlib
import json
import os
import re
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import requests

try:
    from dotenv import load_dotenv

    load_dotenv()
except ImportError:
    pass

def _option(name):
    """Value after --name in the command line, or None."""
    return sys.argv[sys.argv.index(name) + 1] if name in sys.argv else None


# --tier hard        run only that tier (default: all, with elimination)
# --from file.json   test only the models that "passed all" in that earlier result file
# --models a,b,c     test only these model ids
TIER_ONLY = _option("--tier")
MODELS_ONLY = _option("--models").split(",") if _option("--models") else None
FROM_FILE = _option("--from")
RESUME = "--resume" in sys.argv
PROVIDERS_ONLY = _option("--providers").split(",") if _option("--providers") else None
OUTPUT = next((a for i, a in enumerate(sys.argv[1:], 1)
               if not a.startswith("--") and sys.argv[i - 1] not in ("--tier", "--from", "--models", "--providers")),
              "test-results/tier_results.json")

KILO = ("Kilo", None, "https://api.kilo.ai/api/gateway", 4, [
    "kilo-auto/free", "upstage/solar-mini-4-5-free", "stealth/glyph-cluster",
    "nvidia/nemotron-3.5-super-vl:free",
    "recursive/flint-v1.1:free", "liquid/lfm-3-1.7b:free",
    "nvidia/nemotron-3.5-lightning:free",
    "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free"])

# (name, key variable or None, base URL, seconds between calls to one model, models)
PROVIDERS = [
    ("Groq", "GROQ_API_KEY", "https://api.groq.com/openai/v1", 3, [
        "openai/gpt-oss-120b", "openai/gpt-oss-20b", "qwen/qwen3.8-27b",
        "meta-models/muse-spark-open"]),  # the last one needs the org to accept its terms
    KILO,
    ("Gemini", "GEMINI_API_KEY",
     "https://generativelanguage.googleapis.com/v1beta/openai", 13, [  # 5 a minute
         "gemini-4-hydrogen", "gemini-3.8-flash", "gemini-3.6-flash",
         "gemini-3.5-flash-lite", "gemini-3.1-flash-lite",
         "gemini-3-flash-preview", "gemini-2.5-flash-lite"]),
    ("OpenRouter", "OPENROUTER_API_KEY", "https://openrouter.ai/api/v1", 5, [
        "z-ai/glm-5.3:free", "google/gemma-4-31b-it:free",
        "google/gemma-4-26b-a4b-it:free", "nvidia/nemotron-3.5-super-vl:free",
        "recursive/flint-v1.1:free", "liquid/lfm-3-1.7b:free",
        "nvidia/nemotron-3-ultra-550b-a55b:free",
        "nvidia/nemotron-3.5-lightning:free",
        "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free"]),
    ("SambaNova", "SAMBANOVA_API_KEY", "https://api.sambanova.ai/v1", 5, [
        "gpt-oss-120b", "gemma-4-31B-it", "MiniMax-M3.1-Flash", "GLM-5.3"]),
    ("Z.AI", "ZAI_API_KEY", "https://api.z.ai/api/paas/v4", 5, [
        "glm-4.7-flash", "glm-4.5-flash", "glm-4.6v-flash"]),
    ("NVIDIA", "NVIDIA_API_KEY", "https://integrate.api.nvidia.com/v1", 3, [
        "z-ai/glm-5.3-flash", "moonshotai/kimi-k3.1-pro", "minimaxai/minimax-m3.1-flash",
        "qwen/qwen4-35b-a3b", "stepfun-ai/step-5-preview", "poolside/laguna-xs-2.1",
        "thinkingmachines/inkling-2-small", "thinkingmachines/inkling-2-mini",
        "nvidia/nemotron-3-ultra-550b-a55b", "nvidia/nemotron-3.5-super-vl-120b-a12b",
        "nvidia/nemotron-3.5-lightning-30b-a3b",
        "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning", "nvidia/nemotron-3.5-bolt-e4b",
        "google/gemma-3-12b-it", "google/gemma-3-4b-it"]),
    # needs both CLOUDFLARE_API_TOKEN and CLOUDFLARE_ACCOUNT_ID (the id is part of the URL)
    ("Cloudflare", "CLOUDFLARE_API_TOKEN",
     "https://api.cloudflare.com/client/v4/accounts/{CLOUDFLARE_ACCOUNT_ID}/ai/v1", 3, [
         "@cf/openai/gpt-oss-120b", "@cf/openai/gpt-oss-20b", "@cf/qwen/qwen3.8-27b",
         "@cf/qwen/qwen3-30b-a3b-fp8", "@cf/qwen/qwq-32b",
         "@cf/qwen/qwen2.5-coder-32b-instruct", "@cf/google/gemma-4-26b-a4b-it",
         "@cf/google/gemma-3-12b-it", "@cf/zai-org/glm-4.7-flash",
         "@cf/nvidia/nemotron-3-120b-a12b", "@cf/moonshotai/kimi-k2.5",
         "@cf/meta/llama-3.3-70b-instruct-fp8-fast",
         "@cf/meta/llama-4-scout-17b-16e-instruct", "@cf/meta/llama-3.2-1b-instruct",
         "@cf/meta/llama-3.2-3b-instruct", "@cf/meta/llama-3.2-11b-vision-instruct",
         "@cf/meta/llama-3.1-8b-instruct-fp8", "@cf/meta/llama-3.1-8b-instruct-fp8-fast",
         "@cf/mistralai/mistral-small-3.1-24b-instruct",
         "@cf/deepseek-ai/deepseek-r1-distill-qwen-32b",
         "@cf/aisingapore/gemma-sea-lion-v4-27b-it", "@cf/ibm-granite/granite-4.0-h-micro",
         "@cf/daily-co/phonellm-mini-alpha-2"]),
    # only the two models its own models page marks "Free" (checked 2026-12-23)
    ("CLoD", "CLOD_API_KEY", "https://api.clod.io/v1", 3,
     ["clod/gemma-4-31b-it", "clod/qwen3p5-9b"]),
    # free ids from api.orcarouter.ai/api/free-package/public (2026-12-23); 10 a minute
    ("OrcaRouter", "ORCAROUTER_API_KEY", "https://api.orcarouter.ai/v1", 7,
     ["deepseek/deepseek-v4.1-flash-1214-free", "z-ai/glm-5.3-flash-free"]),
    # the ":free" ids of api.routeway.ai/v1/models (2026-12-23); 5 a minute, 200 a day
    ("Routeway", "ROUTEWAY_API_KEY", "https://api.routeway.ai/v1", 13, [
        "gemma-4-26b-a4b-it-chimerax:free",
        "gemma-4-26b-a4b-it-darksoul:free",
        "gemma-4-26b-a4b-it-luminous:free",
        "gemma-4-26b-a4b-it-meromero:free",
        "gemma-4-26b-a4b-it-moonlight:free",
        "gemma-4-26b-a4b-it-musica:free",
    ]),
    # chat models of api.sea-lion.ai/v1/models (2026-12-23); 10 a minute a user; the
    # trial key is not for production or commercial use
    ("SEA-LION", "SEALION_API_KEY", "https://api.sea-lion.ai/v1", 7, [
        "aisingapore/Qwen-SEA-LION-v5-397B-A17B-Plus-NVFP4",
        "aisingapore/Qwen-SEA-LION-v5-27B",
        "aisingapore/Qwen-SEA-LION-v4.5-27B-IT",
        "aisingapore/Gemma-SEA-LION-v4-27B-IT",
        "aisingapore/Nemotron-SEA-LION-v4.8-120B-A12B",
    ]),
]

PROVIDER_OF = {url: name for name, _, url, _, _ in PROVIDERS}
# Requests allowed in any 24 hours. Counting a rolling day never goes over a provider's
# own day, whatever hour that resets. A provider or model not listed here (Kilo, Z.AI,
# Cloudflare's neuron budget) is left to the server's own refusals.
DAILY_PER_MODEL = {"Groq": 100, "SambaNova": 20}
DAILY_MODEL = {("Gemini", m): 20 for m in (
    "gemini-4-hydrogen", "gemini-3.8-flash", "gemini-3.6-flash",
    "gemini-3-flash-preview", "gemini-2.5-flash-lite")}
DAILY_MODEL |= {("Gemini", m): 500 for m in (
    "gemini-3.5-flash-lite", "gemini-3.1-flash-lite")}
DAILY_SHARED = {"OpenRouter": 50}  # one budget for all of the provider's free models
# a free plan that refuses a longer answer length than this
MAX_OUTPUT = {"CLoD": 2000}
USAGE_FILE = "request_usage.json"
USAGE_LOCK = threading.Lock()
DAILY_CAP = "daily-cap"  # the status of a request that was not sent


def take_slot(provider, model):
    """Count one request against the daily limit; False = none left, do not send it."""
    if provider in DAILY_SHARED:
        bucket, cap = provider, DAILY_SHARED[provider]
    else:
        bucket = f"{provider}|{model}"
        cap = DAILY_MODEL.get((provider, model), DAILY_PER_MODEL.get(provider))
    if cap is None:
        return True
    with USAGE_LOCK:
        try:
            with open(USAGE_FILE, encoding="utf-8") as f:
                usage = json.load(f)
        except FileNotFoundError:
            usage = {}
        now = time.time()
        sent = [t for t in usage.get(bucket, []) if now - t < 86400]
        if len(sent) >= cap:
            return False
        usage[bucket] = [*sent, now]
        save_json(USAGE_FILE, usage)
    return True


def save_json(path, data):
    """Write whole or not at all, so a killed run never leaves half a file."""
    with open(path + ".tmp", "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    for attempt in range(10):
        try:
            os.replace(path + ".tmp", path)
            return
        except PermissionError:  # Windows: something else has the file open just now
            if attempt == 9:
                raise
            time.sleep(0.3)


def fingerprint(prompt):
    """Short id of a prompt: an answer is only reused for the same question."""
    return hashlib.sha256(prompt.encode()).hexdigest()[:12]


PASS_MARK = {"simple": 4, "medium": 4, "complex": 3, "simple_v1": 4, "medium_v1": 4,
             "complex_v1": 3, "hard_v1": 3, "complex_v2": 3, "simple_v3": 4,
             "complex_v3": 3}


# ---------- checking helpers ----------
def lum(hex_color):
    h = hex_color.strip().lstrip("#")
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    rgb = [int(h[i:i + 2], 16) / 255 for i in (0, 2, 4)]
    lin = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in rgb]
    return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]


def contrast(a, b):
    la, lb = sorted((lum(a), lum(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


def ok_color(v, bg="#ffffff", need=4.5):
    try:
        return contrast(str(v), bg) >= need
    except (ValueError, IndexError):
        return False


def low(v):
    return str(v).lower()


def attr(html, tag, name):
    """Values of attribute `name` on every <tag ...> in the html."""
    out = []
    for m in re.finditer(rf"<{tag}\b([^>]*)>", html, re.I):
        a = re.search(rf"""\b{name}\s*=\s*(?:"([^"]*)"|'([^']*)')""", m.group(1), re.I)
        if a:
            out.append(a.group(1) if a.group(1) is not None else a.group(2))
    return out


def has_word(v, *words):
    return any(w in low(v) for w in words)


def labelled_by_heading(v):
    """aria-labelledby points at the "Sign in" heading, whatever id that heading has."""
    h = str(v).replace("'", '"')
    m = re.search(r'aria-labelledby="([^"]+)"', h, re.I)
    return bool(m) and bool(re.search(
        rf'<h[1-6][^>]*\bid="{re.escape(m.group(1))}"[^>]*>\s*Sign in', h, re.I))


# ---------- tasks: (label, prompt, field, check) ----------
SIMPLE = [
    ("aria-label",
     'A button contains only a magnifying-glass icon and runs a site search. Give its '
     'aria-label. Reply as JSON {"value": "..."}',
     "value", lambda v: has_word(v, "search")),
    ("alt text",
     'Fix this HTML for accessibility: <a href="/"><img src="logo.png"></a> . The '
     'image is the Acme company logo and the link goes to the home page. Reply as '
     'JSON {"html": "..."}',
     "html", lambda v: "alt=" in low(v) and has_word(v, "acme", "home")),
    ("code fix",
     'This Python function should multiply two numbers: def mul(a, b): return a + b . '
     'Reply as JSON {"code": "the fixed function"}',
     "code", lambda v: "a*b" in str(v).replace(" ", "")),
    ("arithmetic",
     'Notebooks cost 35 taka for 5. What do 20 notebooks cost? Reply as JSON '
     '{"answer": number}',
     "answer", lambda v: str(v).split(".")[0] == "140"),
    ("Bengali",
     'বাংলাদেশের জাতীয় ফুলের নাম বাংলায় লেখো। Reply as JSON {"answer": "..."}',
     "answer", lambda v: "শাপলা" in str(v)),
]

MEDIUM = [
    ("input label",
     'Fix this HTML so a screen reader can name the field, keeping the placeholder: '
     '<input type="text" id="email" placeholder="Email"> . Reply as JSON {"html": "..."}',
     "html", lambda v: ("aria-label" in low(v) and "email" in low(v))
     or bool(re.search(r"<label[^>]*for=[\"']email[\"']", str(v), re.I))),
    ("colour contrast",
     'Light grey text #aaaaaa on a white background fails WCAG AA (4.5:1). Give the '
     'lightest grey hex colour you are sure passes on white, or any darker passing '
     'grey. Reply as JSON {"color": "#rrggbb"}',
     "color", lambda v: ok_color(v)),
    ("table headers",
     'Fix this table for accessibility so the first row is a header row: '
     '<table><tr><td>Name</td><td>Age</td></tr><tr><td>Rina</td><td>30</td></tr></table> '
     '. Reply as JSON {"html": "..."}',
     "html", lambda v: len(re.findall(r"<th\b", str(v), re.I)) >= 2),
    ("heading order",
     'This page jumps heading levels: <h1>Shop</h1><h4>Shoes</h4><h4>Bags</h4> . Fix '
     'the heading levels, keep the text. Reply as JSON {"html": "..."}',
     "html", lambda v: "<h4" not in low(v) and "<h2" in low(v) and "shoes" in low(v)),
    ("contrast yes/no",
     'Does white text (#ffffff) on a #777777 background meet WCAG AA 4.5:1 for normal '
     'text? Reply as JSON {"passes": true or false}',
     "passes", lambda v: v is False or low(v) == "false"),
]

COMPLEX = [
    ("four violations",
     'Fix all four accessibility problems in this HTML, change nothing else: '
     '<img src="chart.png"><input type="text" id="q"><button><svg></svg></button>'
     '<a href="/report">click here</a> . The image is a sales chart for 2025, the '
     'input is the search box, the button closes a banner, the link opens the annual '
     'report. Reply as JSON {"html": "..."}',
     "html", lambda v: all([
         bool(attr(str(v), "img", "alt")) and has_word(attr(str(v), "img", "alt")[0], "sales", "chart"),
         ("aria-label" in low(v) and has_word(v, "search")) or "<label" in low(v),
         bool(re.search(r"<button[^>]*aria-label=[\"'][^\"']*(close|dismiss)", str(v), re.I)),
         has_word(re.sub(r"<[^>]+>", "", str(v)), "report") and "click here" not in low(v)
         or bool(re.search(r"<a[^>]*aria-label=[\"'][^\"']*report", str(v), re.I)),
     ])),
    ("custom dialog",
     'Make this modal accessible (role, name, state, keyboard-operable close): '
     '<div class="modal"><h2 id="t">Sign in</h2><span class="x" onclick="closeIt()">x</span>'
     '</div> . Reply as JSON {"html": "..."}',
     "html", lambda v: all([
         bool(re.search(r"role=[\"']dialog[\"']", str(v), re.I)),
         "aria-modal" in low(v),
         labelled_by_heading(v),
         bool(re.search(r"<button[^>]*onclick", str(v), re.I))
         or ("tabindex" in low(v) and "role=\"button\"" in low(v).replace("'", '"')),
     ])),
    ("custom checkbox",
     'Make this fake checkbox accessible without changing its onclick: '
     '<div class="chk" onclick="toggle()"></div> . It labels "Subscribe". Reply as '
     'JSON {"html": "..."}',
     "html", lambda v: all([
         bool(re.search(r"role=[\"']checkbox[\"']", str(v), re.I)),
         "tabindex" in low(v),
         "aria-checked" in low(v),
         "onclick=\"toggle()\"" in low(v).replace("'", '"'),
         "subscribe" in low(v),
     ])),
    ("contrast ratio",
     'Compute the WCAG contrast ratio of #595959 text on a white (#ffffff) background. '
     'Reply as JSON {"ratio": number rounded to 2 decimals}',
     "ratio", lambda v: _near(v, contrast("#595959", "#ffffff"), 0.1)),
    ("keep ids",
     'Fix this link for accessibility with the smallest change. Keep every class and '
     'id, add no visible text: <a class="btn big" id="b1" href="/buy"><i class="icon-cart">'
     '</i></a> . It opens the shopping cart. Reply as JSON {"html": "..."}',
     "html", lambda v: all([
         "btn big" in str(v), "id=\"b1\"" in low(v).replace("'", '"'),
         "icon-cart" in str(v),
         bool(re.search(r"aria-label=[\"'][^\"']*cart", str(v), re.I)),
         re.sub(r"<[^>]+>", "", str(v)).strip() == "",
     ])),
]


def _near(v, target, tol):
    try:
        return abs(float(v) - target) <= tol
    except (TypeError, ValueError):
        return False


# ---------- hard tier: realistic page fragments, many rules at once ----------
def tags(html):
    """Every opening tag as (name, {attribute: value}) in document order."""
    out = []
    for m in re.finditer(r"<([a-zA-Z][\w-]*)\b([^>]*)>", html):
        pair = re.compile(r"""([\w:-]+)\s*=\s*(?:"([^"]*)"|'([^']*)')""")
        attrs = {a.group(1).lower(): a.group(2) if a.group(2) is not None else a.group(3)
                 for a in pair.finditer(m.group(2))}
        for word in re.findall(r"[\w:-]+", pair.sub("", m.group(2))):  # required, hidden
            attrs.setdefault(word.lower(), "")
        out.append((m.group(1).lower(), attrs))
    return out


def by_id(html, ident):
    return next((t for t in tags(html) if t[1].get("id") == ident), None)


def named(attrs, *words):
    """The element has an aria-label (or alt) containing one of the words."""
    text = (attrs.get("aria-label") or attrs.get("alt") or "").lower()
    return any(w in text for w in words)


def inner_text(html, ident):
    """Text inside the element with this id (tags removed), lower case."""
    m = re.search(rf"""<(\w+)\b[^>]*\bid=["']{ident}["'][^>]*>(.*?)</\1>""", html,
                  re.I | re.S)
    return re.sub(r"<[^>]+>", "", m.group(2)).lower() if m else ""


def name_ok(html, ident, *words):
    """The element's accessible name (aria-label, title or its text) has a word."""
    e = by_id(html, ident)
    if not e:
        return False
    label = (e[1].get("aria-label") or e[1].get("title") or "").lower()
    text = inner_text(html, ident)
    return any(w in label or w in text for w in words)


def norm(html):
    return str(html).replace("'", '"')


def hard_many(v):
    h, t = str(v), tags(str(v))
    logo, swirl = by_id(h, "logo"), None
    for name, a in t:
        if name == "img" and a.get("src") == "swirl.png":
            swirl = (name, a)
    labels = re.findall(r"""<label[^>]*for=["']([^"']+)["']""", h, re.I)

    def field(ident, *words):
        e = by_id(h, ident)
        return bool(e) and (ident in labels or named(e[1], *words))
    link = re.search(r"""<a[^>]*href=["']/menu["'][^>]*>(.*?)</a>""", h, re.I | re.S)
    link_ok = bool(link) and ("menu" in re.sub(r"<[^>]+>", "", link.group(1)).lower()
                              or "menu" in (re.search(r"aria-label=[\"']([^\"']*)", link.group(0)) or [0, ""])[1].lower()) \
        and "click here" not in link.group(1).lower()
    return all([
        any(n == "html" and a.get("lang", "").lower().startswith("en") for n, a in t),
        bool(re.search(r"<title>[^<]*acme bakery[^<]*</title>", h, re.I)),
        bool(logo) and named(logo[1], "acme"),
        bool(swirl) and swirl[1].get("alt") == "",
        field("name", "name"), field("mail", "mail"),
        name_ok(h, "go", "send", "submit"),
        link_ok,
    ])


KEEP = ['class="card"', 'data-id="42"', 'id="c1"', 'class="thumb"', 'data-lazy="1"',
        'onclick="zoom(this)"', 'id="close1"', 'onclick="hide(42)"', 'class="x"',
        'id="s1"', 'data-track="search"', 'class="q"']


def hard_keep(v):
    h = norm(v)
    img = next((a for n, a in tags(h) if n == "img"), {})
    close = by_id(h, "close1")
    box = by_id(h, "s1")
    close_ok = bool(close) and name_ok(h, "close1", "close") and (
        close[0] == "button" or (close[1].get("role") == "button" and "tabindex" in close[1]))
    box_ok = bool(box) and (named(box[1], "search")
                            or bool(re.search(r"<label[^>]*for=\"s1\"", h, re.I)))
    return all(k in h for k in KEEP) and "shoe" in img.get("alt", "").lower() \
        and close_ok and box_ok


def hard_dont_overfix(v):
    h = str(v)
    t = tags(h)
    hero = next((a for n, a in t if n == "img" and a.get("src") == "hero.jpg"), {})
    line = next((a for n, a in t if n == "img" and a.get("src") == "line.png"), {})
    buy, mail = by_id(h, "buy"), by_id(h, "e")
    nav = next((a for n, a in t if n == "nav"), {})
    link = re.search(r"""<a[^>]*href=["']/baguette["'][^>]*>(.*?)</a>""", h, re.I | re.S)
    # the address and the file name already say "baguette": only a name counts
    link_ok = bool(link) and "baguette" in re.sub(
        r"""\b(href|src)=("[^"]*"|'[^']*')""", "", link.group(0), flags=re.I).lower()
    return all([
        hero.get("alt") == "Bakers pulling bread from an oven",
        line.get("alt") == "",
        bool(buy) and "aria-label" not in buy[1],
        name_ok(h, "fav", "favo", "like", "save", "wish"),
        bool(mail) and mail[1].get("aria-label") == "Email address",
        nav.get("aria-label") == "Main",
        link_ok,
    ])


HARD_COLORS = [("#767676", "#ffffff", False), ("#777777", "#ffffff", False),
               ("#888888", "#ffffff", True), ("#ff6600", "#ffffff", False),
               ("#0066cc", "#f0f0f0", False), ("#959595", "#ffffff", True)]


def hard_colors(v):
    want = sorted(i + 1 for i, (f, b, big) in enumerate(HARD_COLORS)
                  if contrast(f, b) < (3.0 if big else 4.5))
    return sorted(int(x) for x in v) == want


def hard_tabs(v):
    h = norm(v)
    t1, t2 = by_id(h, "t1"), by_id(h, "t2")
    p1, p2 = by_id(h, "p1"), by_id(h, "p2")
    if not all([t1, t2, p1, p2]):
        return False
    box = next((a for n, a in tags(h) if a.get("class") == "tabs"), {})
    return all([
        box.get("role") == "tablist",
        t1[1].get("role") == "tab", t2[1].get("role") == "tab",
        t1[1].get("aria-selected") == "true", t2[1].get("aria-selected") == "false",
        t1[1].get("aria-controls") == "p1", t2[1].get("aria-controls") == "p2",
        t1[1].get("tabindex") == "0", t2[1].get("tabindex") == "-1",
        p1[1].get("role") == "tabpanel", p2[1].get("role") == "tabpanel",
        p1[1].get("aria-labelledby") == "t1", p2[1].get("aria-labelledby") == "t2",
        'onclick="show(1)"' in h, 'onclick="show(2)"' in h,
    ])


HARD = [
    ("eight problems at once",
     ('Fix every accessibility problem in this page. Keep every id and src. Facts: the '
      'page is English, its title is "Acme Bakery", logo.png is the Acme Bakery logo, '
      'swirl.png is purely decoration, the two fields are the full name and the email '
      'address, the round button sends the form, and the link opens the menu page. '
      'Reply as JSON {"html": "the whole fixed page"}\n'
      '<!DOCTYPE html><html><head><meta charset="utf-8"></head><body>'
      '<img src="logo.png" id="logo"><img src="swirl.png" class="deco">'
      '<form><input type="text" id="name"><input type="email" id="mail">'
      '<button id="go"><svg></svg></button></form>'
      '<a href="/menu">click here</a></body></html>'),
     "html", hard_many),
    ("keep every id and handler",
     ('Fix the accessibility problems in this card. Keep every id, class, data-* '
      'attribute and onclick exactly as it is. Facts: the photo shows red running '
      'shoes, the x closes the card, the input is a search box. You may change span to '
      'button. Reply as JSON {"html": "..."}\n'
      '<div class="card" data-id="42" id="c1"><img src="a.png" class="thumb" '
      'data-lazy="1" onclick="zoom(this)"><span class="x" id="close1" '
      'onclick="hide(42)">×</span><input class="q" id="s1" data-track="search" '
      'type="text"></div>'),
     "html", hard_keep),
    ("do not over-fix",
     ('Fix only what is broken in this HTML and change nothing that is already '
      'correct. Facts: the round button with the svg saves the item to favourites, '
      'the link goes to the baguette page and shows a baguette photo. Reply as JSON '
      '{"html": "..."}\n'
      '<nav aria-label="Main"><a href="/">Home</a><a href="/shop">Shop</a></nav>'
      '<img src="hero.jpg" alt="Bakers pulling bread from an oven">'
      '<img src="line.png" alt=""><button id="buy">Buy now</button>'
      '<button id="fav"><svg></svg></button>'
      '<input id="e" type="email" aria-label="Email address">'
      '<a href="/baguette"><img src="p.png"></a>'),
     "html", hard_dont_overfix),
    ("six colour pairs",
     ('Using WCAG AA (4.5:1 for normal text, 3:1 for large text), which of these '
      'text/background pairs fail? 1) #767676 on #ffffff, normal. 2) #777777 on '
      '#ffffff, normal. 3) #888888 on #ffffff, large. 4) #ff6600 on #ffffff, normal. '
      '5) #0066cc on #f0f0f0, normal. 6) #959595 on #ffffff, large. Reply as JSON '
      '{"fails": [numbers of the failing pairs]}'),
     "fails", hard_colors),
    ("tabs widget",
     ('Make this tab widget accessible with the full ARIA tabs pattern (tablist, tab, '
      'tabpanel, selected state, linked ids, roving tabindex where the selected tab is '
      'the only one reachable by Tab). Keep ids, classes and onclick. Reply as JSON '
      '{"html": "..."}\n'
      '<div class="tabs"><div class="tab active" id="t1" onclick="show(1)">Details'
      '</div><div class="tab" id="t2" onclick="show(2)">Reviews</div></div>'
      '<div class="panel" id="p1">About</div><div class="panel" id="p2" hidden>'
      'Five stars</div>'),
     "html", hard_tabs),
]


# ---------- complex tier, version 2 (harder than the first complex and hard tiers) ----------
def _attr_of(html, ident, name):
    e = by_id(html, ident)
    return e[1].get(name) if e else None


def c2_form_errors(v):
    h = norm(v)
    labels = re.findall(r'<label[^>]*for="([^"]+)"', h, re.I)
    mail, pw = by_id(h, "mail"), by_id(h, "pw")
    err = by_id(h, "e-mail")
    if not (mail and pw and err):
        return False
    pw_desc = (pw[1].get("aria-describedby") or "").split()
    return all([
        all(i in labels or e[1].get("aria-label") or e[1].get("aria-labelledby")
            for i, e in (("mail", mail), ("pw", pw))),
        "e-mail" in (mail[1].get("aria-describedby") or "").split(),
        mail[1].get("aria-invalid") == "true",
        pw[1].get("aria-invalid") in (None, "false"),
        "h-pw" in pw_desc,
        err[1].get("role") == "alert" or err[1].get("aria-live") in ("polite", "assertive"),
        "required" in mail[1] or mail[1].get("aria-required") == "true",
        "required" in pw[1] or pw[1].get("aria-required") == "true",
    ])


def c2_menu(v):
    h = norm(v)
    btn, menu = by_id(h, "mb"), by_id(h, "m1")
    if not (btn and menu):
        return False
    items = [a for n, a in tags(h) if a.get("role") == "menuitem"]
    return all([
        btn[1].get("aria-expanded") in (None, "false"),
        btn[1].get("aria-haspopup") in ("true", "menu"),
        menu[1].get("role") == "menu",
        len(items) == 3, all(a.get("tabindex") == "-1" for a in items),
        len([1 for n, a in tags(h) if n == "li" and a.get("role") == "none"]) == 3,
        'onclick="toggleMenu()"' in h,
    ])


def c2_table(v):
    h = norm(v)
    cap = re.search(r"<caption[^>]*>(.*?)</caption>", h, re.I | re.S)
    nums = re.findall(r"<td[^>]*>\s*(\d+)\s*</td>", h)
    cells = [(m.group(1).lower(), re.sub(r"<[^>]+>", "", m.group(2)).strip())
             for m in re.finditer(r"<th\b([^>]*)>(.*?)</th>", h, re.I | re.S)]

    def scope_of(text):
        return sorted(
            (re.search(r"""scope=["'](\w+)["']""", a) or [0, ""])[1]
            for a, txt in cells if txt == text)
    spans = [re.search(r"""colspan=["']?2""", a) is not None
             for a, txt in cells if txt in ("Q1", "Q2")]
    return all([
        bool(cap) and "2025" in cap.group(1),
        scope_of("Q1") == ["colgroup"], scope_of("Q2") == ["colgroup"],
        scope_of("Sales") == ["col", "col"], scope_of("Cost") == ["col", "col"],
        scope_of("Rina") == ["row"], scope_of("Karim") == ["row"],
        spans == [True, True],
        sorted(nums) == sorted(["10", "4", "12", "5", "9", "6", "11", "7"]),
    ])


def c2_cards(v):
    h = norm(v)
    t = tags(h)
    cards = [(n, a) for n, a in t if a.get("id") in ("k1", "k2", "k3")]
    if len(cards) != 3:
        return False
    # key handlers added by a script are as good as onkeydown attributes
    scripted = any("card" in js and re.search(r'addEventListener\(\s*"key(down|up|press)"', js)
                   for js in re.findall(r"<script\b[^>]*>(.*?)</script>", h, re.I | re.S))
    for n, a in cards:
        native = n in ("button", "a")
        keys = scripted or "onkeydown" in a or "onkeyup" in a or "onkeypress" in a
        if not native and not (a.get("role") in ("button", "link") and a.get("tabindex") == "0"
                               and keys):
            return False
        if native and n == "a" and "href" not in a:
            return False
    return all(f'onclick="open({i})"' in h for i in (1, 2, 3))


def c2_colour(v):
    import colorsys
    try:
        c = str(v).strip().lstrip("#")
        if len(c) != 6:
            return False
        r, g, b = (int(c[i:i + 2], 16) / 255 for i in (0, 2, 4))
        hue = colorsys.rgb_to_hsv(r, g, b)[0] * 360
        ratio = contrast("#" + c, "#ffffff")
        # keep the orange hue (#ff6600 is 24 degrees), reach 4.5:1, change it as little as
        # possible (not darker than needed by a wide margin)
        return abs(hue - 24) <= 8 and 4.5 <= ratio <= 6.0
    except ValueError:
        return False


COMPLEX2 = [
    ("form errors",
     ('Make this sign-in form accessible. The email is wrong and its error message must '
      'be tied to the field and announced when it shows. The password is fine but has a '
      'hint that must be tied to it. Both fields are required. Keep every id. Reply as '
      'JSON {"html": "..."}\n'
      '<form><div>Email<input type="text" id="mail" value="rina@"></div>'
      '<span class="err" id="e-mail">Enter a valid email address</span>'
      '<div>Password<input type="password" id="pw"></div>'
      '<span class="hint" id="h-pw">At least 8 characters</span></form>'),
     "html", c2_form_errors),
    ("menu button",
     ('Apply the ARIA menu-button pattern to this closed dropdown (button popup and expanded state, '
      'menu role, menu items, roving tabindex starting with all items '
      'at -1, list items hidden from the roles). Keep ids and the onclick. Reply as JSON '
      '{"html": "..."}\n'
      '<button id="mb" onclick="toggleMenu()">Account</button><ul id="m1" hidden>'
      '<li><a href="/profile">Profile</a></li><li><a href="/orders">Orders</a></li>'
      '<li><a href="/logout">Log out</a></li></ul>'),
     "html", c2_menu),
    ("grouped table",
     ('Make this table accessible: a caption "Sales and cost 2025", the Q1 and Q2 cells '
      'are column-group headers spanning two columns, the Sales and Cost cells are column '
      'headers, the names are row headers. Keep every number. Reply as JSON '
      '{"html": "..."}\n'
      '<table><tr><td></td><th colspan="2">Q1</th><th colspan="2">Q2</th></tr>'
      '<tr><td></td><td>Sales</td><td>Cost</td><td>Sales</td><td>Cost</td></tr>'
      '<tr><td>Rina</td><td>10</td><td>4</td><td>12</td><td>5</td></tr>'
      '<tr><td>Karim</td><td>9</td><td>6</td><td>11</td><td>7</td></tr></table>'),
     "html", c2_table),
    ("clickable cards",
     ('These three cards react to the mouse only. Make every one work for keyboard and '
      'screen reader users. Keep ids and every onclick exactly. Reply as JSON '
      '{"html": "..."}\n'
      '<div class="card" id="k1" onclick="open(1)">Bread</div>'
      '<div class="card" id="k2" onclick="open(2)">Cake</div>'
      '<div class="card" id="k3" onclick="open(3)">Tea</div>'),
     "html", c2_cards),
    ("brand colour",
     ('The orange #ff6600 text on white fails WCAG AA (4.5:1). Give the orange (same '
      'hue) with the smallest change that reaches at least 4.5:1 on white. Reply as '
      'JSON {"color": "#rrggbb"}'),
     "color", c2_colour),
]

# Default run: simple, medium, complex (the harder version 2). The first complex tier and
# the hard tier of 2020-12-20 stay available as complex_v1 and hard_v1 (--tier complex_v1).

# ---------- version 3 tiers: calibrated so that the tiers separate models ----------
def blend(fg, alpha, bg):
    f = [int(fg.lstrip("#")[i:i + 2], 16) for i in (0, 2, 4)]
    b = [int(bg.lstrip("#")[i:i + 2], 16) for i in (0, 2, 4)]
    return "#" + "".join(f"{round(alpha * x + (1 - alpha) * y):02x}" for x, y in zip(f, b))


def s3_images(v):
    h = norm(v)
    t = tags(h)

    def alt_of(src):
        return next((a.get("alt") for n, a in t if n == "img" and a.get("src") == src), None)
    return all([
        has_word(alt_of("logo.png") or "", "acme"),
        alt_of("divider.png") == "",
        has_word(alt_of("mug.jpg") or "", "mug"),
    ])


def s3_code(v):
    c = str(v).replace(" ", "")
    return "%2==0" in c and ("xs[-1]" in c or "xs[len(xs)-1]" in c)


def s3_pairs(v):
    return isinstance(v, list) and [x is True or low(x) == "true" for x in v] == [True, False] \
        and len(v) == 2


SIMPLE3 = [
    ("three images",
     ('Fix the accessibility of these images. Facts: logo.png is the Acme company logo, '
      'divider.png is only a decorative line, mug.jpg is a photo of a blue ceramic mug '
      'for sale. Reply as JSON {"html": "..."}\n'
      '<img src="logo.png"><img src="divider.png"><img src="mug.jpg">'),
     "html", s3_images),
    ("two-step sum",
     ('Pens cost 40 taka for 3. Notebooks cost 35 taka for 5. What do 12 pens and 8 '
      'notebooks cost together? Reply as JSON {"answer": number}'),
     "answer", lambda v: str(v).split(".")[0] == "216"),
    ("two code bugs",
     ('Fix both bugs. def is_even(n): return n % 2 == 1  and  def last(xs): return '
      'xs[len(xs)] . Reply as JSON {"code": "both fixed functions"}'),
     "code", s3_code),
    ("Bengali poet",
     'বাংলাদেশের জাতীয় কবি কে? বাংলায় নাম লেখো। Reply as JSON {"answer": "..."}',
     "answer", lambda v: "নজরুল" in str(v)),
    ("two contrast checks",
     ('For normal text, does each colour pass WCAG AA (4.5:1) on a white background? '
      'a) #595959  b) #999999. Reply as JSON {"answer": [true or false for a, true or '
      'false for b]}'),
     "answer", s3_pairs),
]


def c3_bigpage(v):
    h = norm(v)
    t = tags(h)
    labels = set(re.findall(r'<label[^>]*for="([^"]+)"', h, re.I))

    def field_ok(ident, *words):
        e = by_id(h, ident)
        return bool(e) and (ident in labels or named(e[1], *words)
                            or bool(e[1].get("aria-labelledby")))
    home = re.search(r'<a[^>]*href="/"[^>]*>(.*?)</a>', h, re.I | re.S)
    home_ok = bool(home) and "home" in (home.group(0).lower())
    menu = re.search(r'<a[^>]*href="/menu"[^>]*>(.*?)</a>', h, re.I | re.S)
    menu_ok = bool(menu) and "menu" in menu.group(0).lower().replace("/menu", "") \
        and "click here" not in re.sub(r"<[^>]+>", "", menu.group(1)).lower()
    deco = by_id(h, "deco")
    alert = by_id(h, "al")
    logo = by_id(h, "logo")
    kept = all(by_id(h, i) for i in ("logo", "n", "m", "city", "msg", "go", "al", "deco",
                                     "x1", "x2"))
    return all([
        kept,
        any(n == "html" and a.get("lang", "").lower().startswith("en") for n, a in t),
        bool(re.search(r"<title>[^<]*acme bakery[^<]*</title>", h, re.I)),
        bool(logo) and named(logo[1], "acme"),
        home_ok, menu_ok,
        "<h4" not in h.lower() and "<h2" in h.lower(),
        field_ok("n", "name"), field_ok("m", "mail"), field_ok("city", "city"),
        field_ok("msg", "message", "comment"),
        name_ok(h, "go", "send", "submit"),
        len(re.findall(r"<th\b", h, re.I)) >= 2,
        bool(alert) and (alert[1].get("role") == "alert"
                         or alert[1].get("aria-live") in ("polite", "assertive")),
        bool(deco) and deco[1].get("alt") == "",
        name_ok(h, "x1", "bread"), name_ok(h, "x2", "cake"),
    ])


def c3_alpha(v):
    eff = blend("#000080", 0.55, "#ffeecc")
    return _near(v, contrast(eff, "#ffeecc"), 0.1)


_BIGPAGE = (
    '<!DOCTYPE html><html><head><meta charset="utf-8"></head><body>'
    '<img src="logo.png" id="logo"><nav><a href="/"><i class="icon-home"></i></a>'
    '<a href="/menu">click here</a></nav><h1>Acme Bakery</h1><h4>Today</h4>'
    '<form><input type="text" id="n"><input type="email" id="m">'
    '<select id="city"><option>Dhaka</option></select><textarea id="msg"></textarea>'
    '<button id="go"><svg></svg></button></form>'
    '<table><tr><td>Item</td><td>Price</td></tr><tr><td>Bread</td><td>40</td></tr></table>'
    '<div class="alert" id="al">Saved</div><img src="deco.png" id="deco">'
    '<a href="/x" id="x1">Read more</a><a href="/y" id="x2">Read more</a></body></html>')


def _pick(tasks, *labels):
    by = {t[0]: t for t in tasks}
    return [by[x] for x in labels]


MEDIUM3 = (_pick(HARD, "do not over-fix", "keep every id and handler", "tabs widget")
           + _pick(COMPLEX2, "clickable cards") + _pick(COMPLEX, "custom dialog"))

COMPLEX3 = (_pick(HARD, "six colour pairs") + _pick(COMPLEX2, "brand colour", "grouped table")
            + [
    ("big page, sixteen checks",
     ('Fix every accessibility problem in this page; keep every id. Facts: the page is '
      'English; its title is "Acme Bakery"; logo.png is the Acme Bakery logo; the icon-only '
      'link goes to the home page; the other link opens the menu page; the h4 should be an '
      'h2; the fields are the name, the email, the city and a message; the round button '
      'sends the form; the first table row is the header; the Saved box must be announced '
      'to screen readers; deco.png is purely decoration; the first Read more link is about '
      'bread recipes and the second about cake recipes. Reply as JSON {"html": "the whole '
      'fixed page"}\n' + _BIGPAGE),
     "html", c3_bigpage),
    ("blended text colour",
     ('Text colour #000080 is drawn at 55% opacity on a #ffeecc background. Blend the text '
      'colour with the background (per RGB channel: 0.55 x text + 0.45 x background), then '
      'compute the WCAG contrast ratio between the blended text colour and the '
      '#ffeecc background, rounded to 2 decimals. Reply as JSON {"ratio": number}'),
     "ratio", c3_alpha),
])


# ---------- version 4: harder simple tier (accessibility work) and harder complex tier ----------
def visible_names(fragment):
    """The fragment without attributes that only hold file names, paths or class names, so a
    word such as "cart" is only found when the model really wrote it as a name."""
    return re.sub(r"""\b(src|href|class|id|onclick|type|for)\s*=\s*(?:"[^"]*"|'[^']*')""", "",
                  fragment, flags=re.I).lower()


def s4_two_fixes(v):
    h = norm(v)
    link = re.search(r'<a\b[^>]*href="/cart"[^>]*>.*?</a>', h, re.I | re.S)
    btn = re.search(r"<button\b.*?</button>", h, re.I | re.S)
    return bool(link) and "cart" in visible_names(link.group(0)) and bool(btn) \
        and any(w in visible_names(btn.group(0)) for w in ("close", "dismiss"))


def s4_labels(v):
    h = norm(v)
    labels = {m.group(1): m.group(2).lower() for m in
              re.finditer(r'<label[^>]*for="([^"]+)"[^>]*>(.*?)</label>', h, re.I | re.S)}
    a, b2 = by_id(h, "a"), by_id(h, "b")
    if not (a and b2):
        return False

    def named_by(ident, e, word):
        text = labels.get(ident, "") + " " + (e[1].get("aria-label") or "").lower()
        return word in text
    return named_by("a", a, "mail") and named_by("b", b2, "password") \
        and b2[1].get("type") == "password"


def s4_headings(v):
    found = re.findall(r"<(h[1-6])\b[^>]*>\s*([^<]*?)\s*</h[1-6]>", str(v), re.I)
    return [(t.lower(), x) for t, x in found] == [("h1", "A"), ("h2", "B"), ("h2", "C"),
                                                   ("h3", "D")]


def s4_page(v):
    h = norm(v)
    t = tags(h)
    main = re.search(r"<main\b[^>]*>(.*?)</main>", h, re.I | re.S)
    role_main = re.search(r'<(\w+)\b[^>]*role="main"[^>]*>(.*?)</\1>', h, re.I | re.S)
    inner = (main.group(1) if main else role_main.group(2) if role_main else "")
    return all([
        any(n == "html" and a.get("lang", "").lower().startswith("en") for n, a in t),
        bool(re.search(r"<title>[^<]*shop[^<]*</title>", h, re.I)),
        "Hello" in inner,
    ])


def s4_fails(v):
    return isinstance(v, list) and sorted(int(x) for x in v) == [2, 3]


SIMPLE4 = [
    ("two fixes",
     ('Fix the accessibility of this HTML. Facts: the link goes to the shopping cart, '
      'the button closes a dialog. Reply as JSON {"html": "..."}\n'
      '<a href="/cart"><img src="cart.png"></a><button><svg></svg></button>'),
     "html", s4_two_fixes),
    ("two field labels",
     ('Give both fields an accessible name. Facts: the first is the email address, the '
      'second is the password. Keep the ids and types. Reply as JSON {"html": "..."}\n'
      '<input id="a" type="text"><input id="b" type="password">'),
     "html", s4_labels),
    ("four headings",
     ('Fix the heading levels so no level is skipped and the order of the content stays. '
      'B and C are siblings, so they must stay at the same level as each other; D is a '
      'sub-section of C. <h1>A</h1><h3>B</h3><h3>C</h3><h5>D</h5> . Reply as JSON '
      '{"html": "..."}'),
     "html", s4_headings),
    ("three contrast pairs",
     ('For normal text, which of these text/background pairs fail WCAG AA (4.5:1)? 1) '
      '#767676 on #ffffff  2) #808080 on #ffffff  3) #000000 on #333333. Reply as JSON '
      '{"fails": [numbers of the failing pairs]}'),
     "fails", s4_fails),
    ("page basics",
     ('Fix this page: it is English, its title is "Shop", and the content must be inside '
      'a main landmark. Reply as JSON {"html": "the whole page"}\n'
      '<html><head></head><body><div id="c">Hello</div></body></html>'),
     "html", s4_page),
]


def luminance(hex_color):
    return lum(hex_color)


def c4_luminance(v):
    return _near(v, contrast("#4a6fa5", "#f2d0a4"), 0.03)


def _darkest_grey_needed():
    for g in range(256):
        h = f"#{g:02x}{g:02x}{g:02x}"
        if contrast(h, "#336699") >= 4.5:
            return g
    return None


def c4_grey(v):
    try:
        c = str(v).strip().lstrip("#").lower()
        if len(c) != 6 or not (c[0:2] == c[2:4] == c[4:6]):
            return False
        g = int(c[0:2], 16)
        need = _darkest_grey_needed()
        return need is not None and abs(g - need) <= 1 \
            and contrast("#" + c, "#336699") >= 4.5 - 0.02
    except ValueError:
        return False


def c4_percent(v):
    try:
        want = next(p for p in range(1, 101)
                    if contrast(blend("#ffffff", p / 100, "#336699"), "#336699") >= 4.5)
        return abs(float(v) - want) <= 1
    except (StopIteration, TypeError, ValueError):
        return False


HEADERS_EXPECTED = {"10": {"q1", "s1", "rina"}, "4": {"q1", "c1", "rina"},
                    "12": {"q2", "s2", "rina"}, "5": {"q2", "c2", "rina"},
                    "9": {"q1", "s1", "karim"}, "6": {"q1", "c1", "karim"},
                    "11": {"q2", "s2", "karim"}, "7": {"q2", "c2", "karim"}}


def c4_headers(v):
    h = norm(v)
    cells = {}
    for m in re.finditer(r"<td([^>]*)>\s*(\d+)\s*</td>", h, re.I):
        mm = re.search(r'headers="([^"]*)"', m.group(1))
        cells[m.group(2)] = set(mm.group(1).split()) if mm else set()
    ids_kept = all(re.search(rf'<th[^>]*id="{i}"', h, re.I)
                   for i in ("q1", "q2", "s1", "c1", "s2", "c2", "rina", "karim"))
    return ids_kept and cells == HEADERS_EXPECTED


_BIG2 = (
    '<!DOCTYPE html><html><head><meta charset="utf-8"></head><body>'
    '<header><img src="logo.png" id="logo"><nav aria-label="Main">'
    '<a href="/" id="hm"><i class="icon-home"></i></a><a href="/menu" id="mn">click here</a>'
    '<a href="/about" id="ab">About us</a></nav></header><main><h1>Acme Bakery</h1>'
    '<h4>Today</h4><img src="hero.jpg" id="hero" alt="Bakers pulling bread from an oven">'
    '<form><input type="text" id="n"><input type="email" id="m" aria-label="Email address">'
    '<select id="city"><option>Dhaka</option></select><textarea id="msg"></textarea>'
    '<input type="checkbox" id="ok"><button id="go"><svg></svg></button>'
    '<button id="cancel">Cancel</button></form>'
    '<table><tr><td>Item</td><td>Price</td></tr><tr><td>Bread</td><td>40</td></tr></table>'
    '<div class="alert" id="al">Saved</div><img src="deco.png" id="deco">'
    '<a href="/x" id="x1">Read more</a><a href="/y" id="x2">Read more</a>'
    '<div class="tabs"><div class="tab" id="t1" onclick="show(1)">Info</div>'
    '<div class="tab" id="t2" onclick="show(2)">Reviews</div></div>'
    '<div class="panel" id="p1">A</div><div class="panel" id="p2" hidden>B</div>'
    '</main></body></html>')


def c4_bigpage(v):
    h = norm(v)
    t = tags(h)
    labels = set(re.findall(r'<label[^>]*for="([^"]+)"', h, re.I))

    def field_ok(ident, *words):
        e = by_id(h, ident)
        return bool(e) and (ident in labels or named(e[1], *words)
                            or bool(e[1].get("aria-labelledby")))
    home = re.search(r'<a[^>]*id="hm"[^>]*>(.*?)</a>', h, re.I | re.S)
    mn = re.search(r'<a[^>]*id="mn"[^>]*>(.*?)</a>', h, re.I | re.S)
    t1, t2, p1, p2 = (by_id(h, i) for i in ("t1", "t2", "p1", "p2"))
    hero, ab, em, cancel = by_id(h, "hero"), by_id(h, "ab"), by_id(h, "m"), by_id(h, "cancel")
    box = next((a for n, a in t if a.get("class") == "tabs"), {})
    nav = next((a for n, a in t if n == "nav"), {})
    alert, deco, logo = by_id(h, "al"), by_id(h, "deco"), by_id(h, "logo")
    kept = all(by_id(h, i) for i in ("logo", "hm", "mn", "ab", "hero", "n", "m", "city", "msg",
                                     "ok", "go", "cancel", "al", "deco", "x1", "x2", "t1",
                                     "t2", "p1", "p2"))
    return all([
        kept,
        any(n == "html" and a.get("lang", "").lower().startswith("en") for n, a in t),
        bool(re.search(r"<title>[^<]*acme bakery[^<]*</title>", h, re.I)),
        bool(logo) and named(logo[1], "acme"),
        bool(home) and "home" in visible_names(home.group(0)),
        bool(mn) and "menu" in visible_names(mn.group(0))
        and "click here" not in re.sub(r"<[^>]+>", "", mn.group(1)).lower(),
        "<h4" not in h.lower() and "<h2" in h.lower(),
        field_ok("n", "name"), field_ok("city", "city"), field_ok("msg", "message"),
        field_ok("ok", "offer", "news", "mail", "subscribe"),
        name_ok(h, "go", "send", "submit"),
        len(re.findall(r"<th\b", h, re.I)) >= 2,
        bool(alert) and (alert[1].get("role") == "alert"
                         or alert[1].get("aria-live") in ("polite", "assertive")),
        bool(deco) and deco[1].get("alt") == "",
        name_ok(h, "x1", "bread"), name_ok(h, "x2", "cake"),
        box.get("role") == "tablist",
        bool(t1) and t1[1].get("role") == "tab" and t1[1].get("aria-selected") == "true"
        and t1[1].get("aria-controls") == "p1" and t1[1].get("tabindex") == "0",
        bool(t2) and t2[1].get("role") == "tab" and t2[1].get("aria-selected") == "false"
        and t2[1].get("aria-controls") == "p2" and t2[1].get("tabindex") == "-1",
        bool(p1) and p1[1].get("role") == "tabpanel" and p1[1].get("aria-labelledby") == "t1",
        bool(p2) and p2[1].get("role") == "tabpanel" and p2[1].get("aria-labelledby") == "t2",
        # things that were already right must stay exactly as they were
        bool(hero) and hero[1].get("alt") == "Bakers pulling bread from an oven",
        bool(em) and em[1].get("aria-label") == "Email address",
        nav.get("aria-label") == "Main",
        bool(ab) and inner_text(h, "ab") == "about us",
        bool(cancel) and "aria-label" not in cancel[1],
    ])


COMPLEX4 = [
    ("big page with traps",
     ('Fix every accessibility problem in this page; keep every id; change nothing that '
      'is already correct. Facts: the page is English; its title is "Acme Bakery"; '
      'logo.png is the Acme Bakery logo; the icon-only link goes to the home page; the '
      'link with no useful text opens the menu page; the h4 should be an h2; the fields '
      'are the name, the city, a message and a checkbox "Send me offers"; the round button '
      'sends the form; the first table row is the header; the Saved box must be announced '
      'to screen readers; deco.png is purely decoration; the first Read more link is about '
      'bread recipes and the second about cake recipes; the Info tab is selected and the '
      'tabs need the full ARIA tabs pattern. Reply as JSON {"html": "the whole fixed '
      'page"}\n' + _BIG2),
     "html", c4_bigpage),
    ("darkest grey",
     ('Give the darkest grey (the same value in red, green and blue, as #rrggbb) that '
      'still reaches a WCAG contrast ratio of at least 4.5:1 on a #336699 background. '
      'Reply as JSON {"color": "#rrggbb"}'),
     "color", c4_grey),
    ("headers attribute",
     ('Make every number cell reference all of its headers with the headers attribute '
      '(the column group, the column and the row header, by id). Keep all ids. Reply as '
      'JSON {"html": "..."}\n'
      '<table><tr><td></td><th id="q1" colspan="2">Q1</th><th id="q2" colspan="2">Q2</th>'
      '</tr><tr><td></td><th id="s1">Sales</th><th id="c1">Cost</th><th id="s2">Sales</th>'
      '<th id="c2">Cost</th></tr><tr><th id="rina">Rina</th><td>10</td><td>4</td><td>12</td>'
      '<td>5</td></tr><tr><th id="karim">Karim</th><td>9</td><td>6</td><td>11</td>'
      '<td>7</td></tr></table>'),
     "html", c4_headers),
    ("exact contrast",
     ('Compute the WCAG contrast ratio between the colours #4a6fa5 and #f2d0a4, rounded '
      'to 2 decimals. Reply as JSON {"ratio": number}'),
     "ratio", c4_luminance),
    ("smallest opacity",
     ('White (#ffffff) text is drawn over a #336699 background at some opacity (blended '
      'per RGB channel: opacity x white + (1 - opacity) x background). What is the '
      'smallest whole-number opacity percent for which the contrast ratio between the '
      'blended text colour and the #336699 background reaches at least 4.5:1? Reply as '
      'JSON {"percent": number}'),
     "percent", c4_percent),
]


# ---------- large tasks: long input and long output, scored by the share fixed ----------
_IMG = ["blue ceramic mug", "oak desk lamp", "red leather chair", "stack of old books",
        "silver wristwatch", "green tea tin", "wool winter scarf", "brass door key",
        "paper kite", "glass water jug"]
_FIELD = ["email address", "phone number", "city", "age", "first name", "last name",
          "postcode", "company", "job title", "website"]
_BUTTON = ["save", "delete", "print", "share", "download", "refresh", "search", "undo",
           "upload", "send"]
_LINK = ["pricing", "blog", "contact", "help centre", "careers", "press", "terms",
         "privacy", "sitemap", "downloads"]
_KINDS = ("img", "input", "button", "a")
_WORDS = {"img": _IMG, "input": _FIELD, "button": _BUTTON, "a": _LINK}
LARGE_N = 40


def _large_items(n=LARGE_N, deco=False):
    items = []
    for i in range(1, n + 1):
        kind = _KINDS[(i - 1) % 4]
        word = _WORDS[kind][((i - 1) // 4) % 10]
        if deco and kind == "img" and ((i - 1) // 4) % 5 == 4:
            word = "DECO"  # decorative image: must get an empty alt
        items.append((f"e{i}", kind, word))
    return items


def _large_html(n=LARGE_N, deco=False):
    parts = []
    for ident, kind, _ in _large_items(n, deco):
        if kind == "img":
            parts.append(f'<img id="{ident}" src="p/{ident}.jpg">')
        elif kind == "input":
            parts.append(f'<input id="{ident}" type="text">')
        elif kind == "button":
            parts.append(f'<button id="{ident}"><svg></svg></button>')
        else:
            parts.append(f'<a id="{ident}" href="/{ident}">click here</a>')
    return "<div>" + "".join(parts) + "</div>"


def _large_facts(n=LARGE_N, deco=False):
    lines = []
    for ident, kind, word in _large_items(n, deco):
        if word == "DECO":
            lines.append(f"{ident}: decorative flourish that carries no meaning")
            continue
        what = {"img": "photo of", "input": "field for the", "button": "button that does",
                "a": "link to the"}[kind]
        lines.append(f"{ident}: {what} {word}")
    return "\n".join(lines)


def large_many_elements(html, n=LARGE_N, deco=False):
    """Share of the elements that were fixed with the right meaning, ids kept."""
    h = norm(html)
    labels = {}
    for m in re.finditer(r'<label[^>]*for="([^"]+)"[^>]*>(.*?)</label>', h, re.I | re.S):
        labels[m.group(1)] = m.group(2).lower()
    done = 0
    for ident, kind, word in _large_items(n, deco):
        e = by_id(h, ident)
        if not e:
            continue
        first = word.split()[0]
        if word == "DECO":
            ok = "alt" in e[1] and not (e[1]["alt"] or "").strip()
        elif kind == "img":
            ok = first in (e[1].get("alt") or "").lower()
        elif kind == "input":
            ok = first in labels.get(ident, "") + (e[1].get("aria-label") or "").lower()
        else:
            m = re.search(rf'<{kind}\b[^>]*\bid="{ident}"[^>]*>(.*?)</{kind}>', h,
                          re.I | re.S)
            whole = visible_names(m.group(0)) if m else ""
            ok = first in whole and not (kind == "a" and "click here" in whole
                                         and first not in (e[1].get("aria-label") or ""))
        done += bool(ok)
    return done / n


def large_big_table(html, rows=12, cols=6):
    h = norm(html)
    nums_ok = len(re.findall(r"<td[^>]*>\s*\d+\s*</td>", h, re.I))
    col = len(re.findall(r'<th[^>]*scope="col"', h, re.I))
    row = len(re.findall(r'<th[^>]*scope="row"', h, re.I))
    cap = 1 if re.search(r"<caption[^>]*>[^<]*sales[^<]*</caption>", h, re.I) else 0
    # headers and caption are what is scored; losing numbers scales the score down
    return ((min(col, cols) + min(row, rows) + cap) / (cols + rows + 1)
            * min(nums_ok, rows * cols) / (rows * cols))


_GROUPS = ("home", "work", "other", "mobile", "office", "backup", "previous", "new",
           "old", "spare")


def _field_names(n):
    return [f"{w} {g}" for g in _GROUPS for w in _FIELD][:n]


def _form(n):
    return "<form>" + "".join(f'<input id="f{i}" type="text">'
                              for i in range(1, n + 1)) + "</form>"


def _table(rows, cols):
    head = "<tr><td>Region</td>" + "".join(f"<td>M{c}</td>" for c in range(1, cols + 1)) \
        + "</tr>"
    body = "".join(f"<tr><td>Region{r}</td>"
                   + "".join(f"<td>{r * 10 + c}</td>" for c in range(cols)) + "</tr>"
                   for r in range(1, rows + 1))
    return "<table>" + head + body + "</table>"


def large_fields(html, n=30):
    h = norm(html)
    labels = {m.group(1): m.group(2).lower() for m in
              re.finditer(r'<label[^>]*for="([^"]+)"[^>]*>(.*?)</label>', h, re.I | re.S)}
    done = 0
    names = _field_names(n)
    for i in range(1, n + 1):
        e = by_id(h, f"f{i}")
        if not e:
            continue
        name = (labels.get(f"f{i}", "") + " " + (e[1].get("aria-label") or "").lower())
        required_needed = i % 3 == 0
        required_ok = ("required" in e[1] or e[1].get("aria-required") == "true") \
            == required_needed
        done += (names[i - 1].split()[0] in name) and required_ok
    return done / n


_FIELD30 = [f"{w} {n}" for n in ("home", "work", "other") for w in _FIELD]
_TABLE = ("<table><tr><td>Region</td><td>Jan</td><td>Feb</td><td>Mar</td><td>Apr</td>"
          "<td>May</td><td>Jun</td></tr>" + "".join(
              f"<tr><td>Region{r}</td>" + "".join(f"<td>{r * 10 + c}</td>" for c in range(6))
              + "</tr>" for r in range(1, 13)) + "</table>")
_FORM30 = "<form>" + "".join(f'<input id="f{i}" type="text">' for i in range(1, 31)) + "</form>"

LARGE = [
    ("forty elements",
     ("Fix the accessibility of all 40 elements in this HTML (images need alt text, "
      "inputs need labels, buttons need names, links need a meaningful name instead of "
      "\"click here\"). Keep every id. What each element is:\n" + _large_facts()
      + '\nReply as JSON {"html": "the whole fixed HTML"}\n' + _large_html()),
     "html", large_many_elements),
    ("big table",
     ('Make this sales table accessible: a caption containing the word "sales", the '
      'first row cells are column headers (th with scope col), the first column cells '
      'are row headers (th with scope row). Keep every number. Reply as JSON '
      '{"html": "..."}\n' + _TABLE),
     "html", large_big_table),
    ("thirty fields",
     ("Give each of the 30 fields in this form an accessible name using a label element "
      "with for. Keep ids. Fields, in order f1 to f30: "
      + "; ".join(f"f{i} = {_FIELD30[i - 1]}" for i in range(1, 31))
      + ". Fields whose number is a multiple of 3 are required, so add the required "
      'attribute only to those. Reply as JSON {"html": "..."}\n' + _FORM30),
     "html", large_fields),
]


HUGE = [
    ("hundred fifty elements",
     ("Fix the accessibility of all 150 elements in this HTML (images need alt text, "
      "inputs need labels, buttons need names, links need a meaningful name instead of "
      "\"click here\"). Decorative images that carry no meaning must get an empty alt "
      "(alt=\"\"). Keep every id. What each element is:\n" + _large_facts(150, True)
      + '\nReply as JSON {"html": "the whole fixed HTML"}\n' + _large_html(150, True)),
     "html", lambda h: large_many_elements(h, 150, True)),
    ("forty row table",
     ('Make this sales table accessible: a caption containing the word "sales", the '
      'first row cells are column headers (th with scope col), the first column cells '
      'are row headers (th with scope row). Keep every number. Reply as JSON '
      '{"html": "..."}\n' + _table(40, 8)),
     "html", lambda h: large_big_table(h, 40, 8)),
    ("hundred fields",
     ("Give each of the 100 fields in this form an accessible name using a label element "
      "with for. Keep ids. Fields, in order f1 to f100: "
      + "; ".join(f"f{i} = {_field_names(100)[i - 1]}" for i in range(1, 101))
      + ". Fields whose number is a multiple of 3 are required, so add the required "
      'attribute only to those. Reply as JSON {"html": "..."}\n' + _form(100)),
     "html", lambda h: large_fields(h, 100)),
]


def run_large(provider, key, base_url, gap, model, tasks=None, max_tokens=4500,
              timeout=240, old=None, save=None):
    """Each large task once. Result per task: share fixed, seconds, tokens, whether the
    answer was cut off (finish reason), and the failure reason when no answer came."""
    saved = (old or {}).get("large", {})
    result = {**(old or {}), "provider": provider, "model": model, "large": dict(saved)}
    for label, prompt, field, check in (tasks or LARGE):
        before = saved.get(label, {})
        if before.get("share") is not None and before.get("prompt") == fingerprint(prompt):
            continue
        start = time.monotonic()
        status, text, wait = ask(base_url, key, model, prompt, max_tokens=max_tokens,
                                 timeout=timeout)
        for _ in range(3):
            if status == 429 and wait <= 60:
                time.sleep(wait + 1)
            elif status in (0, 502, 503):
                time.sleep(20)
            else:
                break
            start = time.monotonic()
            status, text, wait = ask(base_url, key, model, prompt,
                                     max_tokens=max_tokens, timeout=timeout)
        seconds = round(time.monotonic() - start, 1)
        meta = dict(LAST_META.get(model, {})) if status == 200 else {}
        entry = {"status": status, "seconds": seconds, **meta}
        if status == 200:
            data = parse(text)
            if data is None or field not in data:
                entry.update(outcome="format", share=0.0)
                WRONG_TEXT.setdefault(model, {}).setdefault(label, []).append(text[:700])
            else:
                try:
                    entry.update(outcome="answered", share=round(check(data[field]), 3))
                except Exception:
                    entry.update(outcome="wrong", share=0.0)
        else:
            entry.update(outcome=f"incomplete:{status}", share=None)
        entry["prompt"] = fingerprint(prompt)
        result["large"][label] = entry
        if save:
            save(result)
        time.sleep(max(gap, 20))  # big requests also use up the per-minute token limit
    line = {k: (v["share"], v.get("finish_reason")) for k, v in result["large"].items()}
    print(f"{provider} | {model} | large | {line}", flush=True)
    return result

ALL_TIERS = [("simple", SIMPLE4), ("medium", MEDIUM3), ("complex", COMPLEX4)]
# older versions, kept so their results can be repeated: --tier simple_v1 and so on
LEGACY_TIERS = [("simple_v1", SIMPLE), ("medium_v1", MEDIUM), ("complex_v1", COMPLEX),
                ("hard_v1", HARD), ("complex_v2", COMPLEX2), ("simple_v3", SIMPLE3),
                ("complex_v3", COMPLEX3)]
TIERS = [t for t in ALL_TIERS + LEGACY_TIERS if t[0] == TIER_ONLY] if TIER_ONLY \
    else ALL_TIERS
# seconds and generated tokens of every answer, per model (one thread per model)
TIMES = {}
# limit information the servers send back: the latest rate-limit headers per model
# and the text of the first 429 answer (it often says which limit was hit)
LIMIT_HEADERS = {}
FIRST_429 = {}
# the text of answers judged wrong or in the wrong format, so a checker mistake can be found
WRONG_TEXT = {}


# ---------- calling ----------
LAST_META = {}  # per model: finish reason, prompt and generated tokens of the last answer


def ask(base_url, key, model, prompt, max_tokens=3000, timeout=90):
    """Return (status, text, retry_after). status 200 = answered; 0 = timeout.

    A successful answer also adds (seconds, generated tokens) to TIMES[model].
    """
    headers = {"Authorization": f"Bearer {key}"} if key else {}
    body = {"model": model, "messages": [{"role": "user", "content": prompt}],
            "temperature": 0, "max_tokens": max_tokens,
            "response_format": {"type": "json_object"}}
    provider = PROVIDER_OF.get(base_url)
    body["max_tokens"] = min(max_tokens, MAX_OUTPUT.get(provider, max_tokens))
    if "Qwen-SEA-LION" in model:
        # its thinking used up every output token and left the answer empty
        body["chat_template_kwargs"] = {"enable_thinking": False}
    if not take_slot(provider, model):
        return DAILY_CAP, "", 0.0
    start = time.monotonic()
    try:
        r = requests.post(f"{base_url}/chat/completions", headers=headers,
                          json=body, timeout=timeout)
        if r.status_code == 400:  # some models reject JSON mode
            if not take_slot(provider, model):
                return DAILY_CAP, "", 0.0
            del body["response_format"]
            r = requests.post(f"{base_url}/chat/completions", headers=headers,
                              json=body, timeout=timeout)
        seen = {k.lower(): v for k, v in r.headers.items()
                if "ratelimit" in k.lower() or k.lower() == "retry-after"}
        if seen:
            LIMIT_HEADERS[model] = seen
        if r.status_code == 429:
            FIRST_429.setdefault(model, r.text[:400])
        if not r.ok:
            try:
                wait = float(r.headers.get("Retry-After", ""))
            except ValueError:
                wait = 30.0
            return r.status_code, "", wait
        body_json = r.json()
        if (body_json["choices"][0].get("finish_reason") == "length"
                and max_tokens < 12000 and provider not in MAX_OUTPUT):
            # cut off by our own limit (thinking can use all of it): the app
            # sets no limit, so ask again with more room before judging
            return ask(base_url, key, model, prompt, max_tokens=12000, timeout=timeout)
        tokens = (body_json.get("usage") or {}).get("completion_tokens")
        LAST_META[model] = {
            "finish_reason": body_json["choices"][0].get("finish_reason"),
            "prompt_tokens": (body_json.get("usage") or {}).get("prompt_tokens"),
            "completion_tokens": tokens}
        TIMES.setdefault(model, []).append((time.monotonic() - start, tokens))
        return 200, body_json["choices"][0]["message"]["content"] or "", 0.0
    except (requests.RequestException, ValueError, KeyError, IndexError, TypeError):
        return 0, "", 30.0


def parse(text):
    text = text.strip()
    if text.startswith("```"):
        text = text.partition("\n")[2].rpartition("```")[0]
    try:
        value = json.loads(text)
    except ValueError:
        return None
    return value if isinstance(value, dict) else None


def run_task(ctx, task):
    """One run: returns 'right', 'wrong', 'format' or 'incomplete:<status>'."""
    base_url, key, model, gap = ctx
    label, prompt, field, check = task
    status, text, wait = ask(base_url, key, model, prompt)
    for _ in range(3):  # busy or rate-limited: wait and try again, up to 3 times
        # a shared daily budget is not spent on retrying a refusal
        if status == 429 and wait <= 60 and PROVIDER_OF.get(base_url) not in DAILY_SHARED:
            time.sleep(wait + 1)
        elif status in (0, 502, 503):
            time.sleep(20)
        else:
            break
        status, text, wait = ask(base_url, key, model, prompt)
    time.sleep(gap)
    if status != 200:
        return f"incomplete:{status}"
    data = parse(text)
    if data is None or field not in data:
        WRONG_TEXT.setdefault(model, {}).setdefault(label, []).append(text[:700])
        return "format"
    try:
        outcome = "right" if check(data[field]) else "wrong"
    except Exception:  # a check failing on odd output is a wrong answer
        outcome = "wrong"
    if outcome == "wrong":
        WRONG_TEXT.setdefault(model, {}).setdefault(label, []).append(text[:700])
    return outcome


def run_tier(ctx, tasks, tier, old=None):
    """old = runs saved by an earlier, unfinished run; answered ones are not asked again."""
    kept = {k: [x for x in r if not x.startswith("incomplete")]
            for k, r in (old or {}).items()}
    runs = {t[0]: kept[t[0]] for t in tasks if kept.get(t[0])}
    for t in tasks:
        if t[0] not in runs:
            runs[t[0]] = [run_task(ctx, t)]
            if runs[t[0]][0].startswith("incomplete"):
                break  # the tier cannot be scored now: keep the requests for later
    if any(r[0].startswith("incomplete") for r in runs.values()):
        return None, runs
    score = sum(r[0] == "right" for r in runs.values())
    need = PASS_MARK[tier]
    if score in (need, need - 1):  # close to the line: 2 more runs of every task
        for t in tasks:
            while len(runs[t[0]]) < 3:
                runs[t[0]].append(run_task(ctx, t))
        if any(x.startswith("incomplete") for r in runs.values() for x in r):
            return None, runs
        score = sum(r.count("right") >= 2 for r in runs.values())
    return score, runs


def test_model(provider, key, base_url, gap, model, old=None, save=None):
    ctx = (base_url, key, model, gap)
    old = old or {}
    old_tiers = old.get("tiers", {})
    result = {**old, "provider": provider, "model": model, "tiers": dict(old_tiers),
              "format_errors": 0, "status": "ok"}
    for tier, tasks in TIERS:
        prompts = {t[0]: fingerprint(t[1]) for t in tasks}
        saved = old_tiers.get(tier, {})
        same = {k: r for k, r in saved.get("runs", {}).items()
                if saved.get("prompts", {}).get(k) == prompts.get(k)}
        score, runs = run_tier(ctx, tasks, tier, same)
        result["format_errors"] += sum(x == "format" for r in runs.values() for x in r)
        failed = [k for k, r in runs.items() if r.count("right") * 2 <= len(r)]
        result["tiers"][tier] = {"score": score, "runs": runs, "wrong_tasks": failed,
                                 "prompts": prompts}
        if save:
            save(result)
        if score is None:
            result["status"] = f"incomplete at {tier}"
            break
        if score < PASS_MARK[tier]:
            result["status"] = f"failed {tier}"
            break
    else:
        result["status"] = "passed all"
    times = sorted(s for s, _ in TIMES.get(model, []))
    if times:
        result["median_seconds"] = round(times[len(times) // 2], 2)
        result["slowest_seconds"] = round(times[-1], 2)
        result["calls_answered"] = len(times)
        rates = sorted(t / s for s, t in TIMES[model] if t and s > 0)
        result["median_tokens_per_second"] = (round(rates[len(rates) // 2], 1)
                                              if rates else None)
    if model in LIMIT_HEADERS:
        result["rate_limit_headers"] = LIMIT_HEADERS[model]
    if model in WRONG_TEXT:
        result["wrong_answers"] = {**old.get("wrong_answers", {}),
                                   **{k: v[:2] for k, v in WRONG_TEXT[model].items()}}
    if model in FIRST_429:
        result["first_429_message"] = FIRST_429[model]
    line = {t: v["score"] for t, v in result["tiers"].items()}
    print(f"{provider} | {model} | {result['status']} | {line} | "
          f"format errors {result['format_errors']}", flush=True)
    return result


def probe_limits(jobs):
    """One tiny request per model; keep the limit headers with the time in
    limit_observations.json, so limits and reset times can be compared across days."""
    import datetime
    path = "limit_observations.json"
    try:
        with open(path, encoding="utf-8") as f:
            records = json.load(f)
    except (OSError, ValueError):
        records = []
    for provider, key, base_url, gap, model in jobs:
        status, _, _ = ask(base_url, key, model, 'Reply as JSON {"ok": 1}')
        record = {"time_utc": datetime.datetime.now(datetime.UTC).isoformat(
            timespec="seconds"), "provider": provider, "model": model, "status": status,
            "headers": LIMIT_HEADERS.get(model, {}), "message_429": FIRST_429.get(model)}
        records.append(record)
        print(provider, model, status, record["headers"] or "no limit headers", flush=True)
        time.sleep(gap)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(records, f, ensure_ascii=False, indent=1)


def measured_now(results, earlier):
    """The levels this run asked something for.

    --resume keeps older answers in the output file. Publishing those too put old
    scores over newer ones from another result file.
    """
    for key, result in results.items():
        tiers = {level: tier for level, tier in result.get("tiers", {}).items()
                 if tier.get("runs") != earlier.get(key, {}).get(level, {}).get("runs")}
        if tiers:
            yield {**result, "tiers": tiers}


def publish_scores(results):
    """Put finished level scores where the "All AI model performance" page reads them."""
    path = os.path.join(os.path.dirname(__file__), "..", "app", "static", "model_tests.json")
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    rows = {(m["provider"], m["model"]): m for m in data["models"]}
    changed = False
    for result in results:
        scores = {
            level: tier["score"]
            for level, tier in result.get("tiers", {}).items()
            if level in data["pass_marks"] and tier.get("score") is not None
        }
        if not scores:
            continue
        key = (result["provider"], result["model"])
        row = rows.setdefault(key, {
            "provider": key[0], "model": key[1],
            "simple": None, "medium": None, "complex": None, "seconds": None,
        })
        row.update(scores)
        if row.get("recheck") in scores:
            del row["recheck"]
            row.pop("note", None)
        row["seconds"] = result.get("median_seconds") or row["seconds"]
        changed = True
    if changed:
        data.update(updated=time.strftime("%Y-%m-%d"), models=list(rows.values()))
        with open(path, "w", encoding="utf-8", newline="\n") as f:
            json.dump(data, f, ensure_ascii=False, indent=1)
            f.write("\n")


def main():
    jobs, skipped = [], []
    passed = None
    if FROM_FILE:
        with open(FROM_FILE, encoding="utf-8") as f:
            passed = {(r["provider"], r["model"]) for r in json.load(f)["results"]
                      if r["status"] == "passed all"}
    for provider, key_name, base_url, gap, models in PROVIDERS:
        if passed is not None:
            models = [m for m in models if (provider, m) in passed]
        if PROVIDERS_ONLY is not None and provider not in PROVIDERS_ONLY:
            continue
        if MODELS_ONLY is not None:
            models = [m for m in models if m in MODELS_ONLY]
        if not models:
            continue
        key = os.environ.get(key_name) if key_name else ""
        if key_name == "GROQ_API_KEY" and not key:
            key = os.environ.get("LLM_API_KEY")  # the name this project uses
        if key_name and not key:
            skipped.append({"provider": provider, "reason": f"{key_name} is not set"})
            print(f"not tested {provider}: {key_name} is not set", flush=True)
            continue
        if "{CLOUDFLARE_ACCOUNT_ID}" in base_url:
            account = os.environ.get("CLOUDFLARE_ACCOUNT_ID")
            if not account:
                skipped.append({"provider": provider,
                                "reason": "CLOUDFLARE_ACCOUNT_ID is not set"})
                print(f"not tested {provider}: CLOUDFLARE_ACCOUNT_ID is not set", flush=True)
                continue
            base_url = base_url.replace("{CLOUDFLARE_ACCOUNT_ID}", account)
        jobs += [(provider, key, base_url, gap, m) for m in models]
    if "--probe-limits" in sys.argv:
        probe_limits(jobs)
        return
    os.makedirs(os.path.dirname(OUTPUT) or ".", exist_ok=True)
    done = {}  # (provider, model) -> result, rewritten to OUTPUT after every step
    if RESUME:
        try:
            with open(OUTPUT, encoding="utf-8") as f:
                done = {(r["provider"], r["model"]): r for r in json.load(f)["results"]}
        except FileNotFoundError:
            print(f"nothing to resume: {OUTPUT} does not exist yet", flush=True)
    earlier = {key: result.get("tiers", {}) for key, result in done.items()}
    lock = threading.Lock()

    def save(result):
        with lock:
            done[result["provider"], result["model"]] = result
            save_json(OUTPUT, {"results": list(done.values()), "not_tested": skipped})

    def one(job):
        provider, model = job[0], job[4]
        old = done.get((provider, model))
        if TIER_ONLY in ("large", "huge"):
            extra = ({"tasks": HUGE, "max_tokens": 16000, "timeout": 900}
                     if TIER_ONLY == "huge" else {})
            save(run_large(*job, old=old, save=save, **extra))
        else:
            save(test_model(*job, old=old, save=save))

    queues = {}
    for job in jobs:
        queues.setdefault(job[0], []).append(job)
    # one request at a time per provider: its per-minute and concurrency limits are shared
    def run_queue(queue):
        for job in queue:
            try:
                one(job)
            except Exception as error:  # report it now and go on with the next model
                print(f"ERROR {job[0]} | {job[4]} | {type(error).__name__}: {error}",
                      flush=True)

    with ThreadPoolExecutor(max_workers=len(queues) or 1) as pool:
        list(pool.map(run_queue, queues.values()))
    save_json(OUTPUT, {"results": list(done.values()), "not_tested": skipped})
    publish_scores(measured_now(done, earlier))


if __name__ == "__main__":
    main()
