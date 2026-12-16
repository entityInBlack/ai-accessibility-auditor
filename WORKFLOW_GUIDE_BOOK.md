# AccessPilot: ম্যানুয়াল টেস্টিং গাইড

## এজেন্টের জন্য নির্দেশনা (এই ফাইল যে এজেন্টকে দেওয়া হবে)

তুমি ব্যবহারকারীকে এই প্রজেক্ট হাতে-কলমে টেস্ট করতে গাইড করবে।

- বাংলায়, সহজ ভাষায় কথা বলো।
- **একবারে একটাই ধাপ** দাও: কোথায় যাবে, কী করবে, কী দেখতে পাওয়ার কথা। তারপর থামো এবং ব্যবহারকারীর উত্তরের অপেক্ষা করো।
- প্রতিটি লেভেল শুরুর আগে দুই-তিন লাইনে বলো ফিচারটা কী কাজ করে।
- ব্যবহারকারী নিজের হাতে টেস্ট করবে। বলা না হলে তুমি নিজে কমান্ড চালিয়ে দেবে না।
- ফল না মিললে আন্দাজে এগিয়ে যেও না। error আর টার্মিনালের লগ চাও, কারণ বের করো। না জিজ্ঞেস করে কোড বদলাবে না।
- `git commit` বা `git push` করবে না।
- `.env` এর `LLM_API_KEY` কখনো দেখতে চাইবে না, প্রিন্টও করবে না।
- প্রতিটি লেভেল শেষে নিচের চেকলিস্টে পাস বা ফেল মনে রাখো, শেষে একটা সারাংশ দাও।

---

## প্রজেক্টটা কী করে

AccessPilot একটা ওয়েবপেজের accessibility সমস্যা খোঁজে। অর্থাৎ অন্ধ, কম দেখতে পান বা শুধু কীবোর্ড চালান এমন মানুষের জন্য পেজে কোথায় বাধা আছে।

ধাপগুলো:

1. আসল (headless) ব্রাউজারে পেজ খোলে।
2. axe-core দিয়ে WCAG 2 A/AA নিয়ম অনুযায়ী সমস্যা খোঁজে।
3. সবচেয়ে গুরুতর ২০টা নিয়ে ফিক্স বানায়।
4. ফিক্সটা পেজে বসিয়ে ওই এলিমেন্ট আবার স্ক্যান করে।
5. সমস্যা সত্যিই গেলে `verified`, না গেলে ফিক্স ফিরিয়ে নেয়।

আপনার আসল ওয়েবসাইট বদলায় না, শুধু রিপোর্ট দেয়।

| কৌশল | মানে | উদাহরণ |
|---|---|---|
| deterministic | কোড নিজে হিসাব করে ঠিক করে | রঙের contrast, `<html lang>` |
| llm | AI লেখা প্রস্তাব করে | লেবেল, বাটন ও লিংকের নাম, ছবির alt |
| manual | মানুষকে দেখতে বলে | heading-এর ক্রম, landmark |

---

## লেভেল ০: চালু করা

সব কমান্ড PowerShell-এ, প্রজেক্ট ফোল্ডারে।

**০.১** ফোল্ডারে যান:

```powershell
cd "C:\11 ALL WORKS\333 Personal Projects\AI accessibility auditor"
```

**০.২** `.env` ফাইলে `LLM_API_KEY` বসানো আছে কিনা এডিটরে দেখে নিন। ফাইল না থাকলে `.env.example` কপি করে `.env` বানান।

**০.৩** সার্ভার চালু করুন। এই টার্মিনাল খোলা রাখুন:

```powershell
.\venv\Scripts\python.exe -m uvicorn app.main:app --reload
```

✅ দেখবেন: `Uvicorn running on http://127.0.0.1:8000`

**০.৪** ব্রাউজারে খুলুন: http://127.0.0.1:8000/health

✅ দেখবেন: `{"status":"ok"}`

---

## লেভেল ১: ওয়েব UI

খুলুন: http://127.0.0.1:8000

| # | কী করবেন | কী দেখার কথা |
|---|---|---|
| ১.১ | ডান পাশের **Theme** বাটনে ক্লিক করুন, তারপর পেজ রিফ্রেশ করুন | light/dark বদলায় এবং রিফ্রেশের পরেও থাকে |
| ১.২ | পেজ রিফ্রেশ করে একবার `Tab` চাপুন | "Skip to main content" লিংক ভেসে ওঠে |
| ১.৩ | **example.com** চিপে ক্লিক করুন | URL বক্সে ঠিকানা বসে যায় |
| ১.৪ | বক্সে `abc` লিখে **Run audit** | "Enter a valid URL" |
| ১.৫ | `http://127.0.0.1:8000` দিয়ে **Run audit** | "That URL can't be scanned" (ভেতরের ঠিকানা আটকানো হয়) |
| ১.৬ | `www.w3.org/WAI/demos/bad/before/home.html` দিয়ে **Run audit** | `https://` নিজে বসে; স্পিনার, টাইমার ও ধাপের তালিকা দেখা যায়; প্রায় ৪–৫ মিনিট পরে ফলাফল (বড় পেজ) |

**১.৬ এর ফলাফলে যা যা পরীক্ষা করবেন** (এটা W3C-এর ইচ্ছে করে সমস্যাওয়ালা demo পেজ):

| # | কী করবেন | কী দেখার কথা |
|---|---|---|
| ১.৭ | উপরের চারটা সংখ্যা দেখুন | Violations found, Processed, Fixes verified, Need manual review |
| ১.৮ | ২০টার বেশি সমস্যা থাকলে | নীল নোটিশ: সব সমস্যা প্রসেস হয়নি। সর্বোচ্চ ২০টা হয়; ২৪০ সেকেন্ডের সময়সীমা শেষ হলে আরও কম (নোটিশের লেখায় rate limit বলা থাকলেও কারণ সময়সীমাও হতে পারে) |
| ১.৯ | status ফিল্টার বাটনগুলোতে ক্লিক করুন | তালিকা সেই অনুযায়ী ছোট হয় |
| ১.১০ | severity ড্রপডাউন থেকে **Critical** | শুধু critical গুলো থাকে |
| ১.১১ | একটা কার্ড পড়ুন | rule, WCAG নম্বর, Before, Suggested fix, Why |
| ১.১২ | **Copy** চেপে কোথাও paste করুন | কোডটা কপি হয়েছে |
| ১.১৩ | **Download JSON** | `accesspilot-report.json` নামে ফাইল নামে |

**১.১৪ Cancel:** আবার **Run audit** চাপুন, কয়েক সেকেন্ড পরে **Cancel**।
✅ "Scan cancelled"। সার্ভার পেছনে কাজ চালিয়ে যায় (API কোটাও খরচ হয়), তাই পরের বড় স্ক্যানের আগে ৪–৫ মিনিট অপেক্ষা করুন, নাহলে কম সমস্যা প্রসেস হতে পারে বা কিছু "Fix failed" হতে পারে।

---

## লেভেল ২: নিজের টেস্ট পেজ (ফিক্সিং বোঝার সবচেয়ে ভালো উপায়)

`test_pages/` এর ফাইলগুলোতে ইচ্ছে করে ভুল রাখা আছে। লোকাল ফাইল UI দিয়ে স্ক্যান করা যায় না, তাই দ্বিতীয় একটা PowerShell টার্মিনাল খুলে প্রজেক্ট ফোল্ডার থেকে চালান।

প্রতিটা চালানোর আগে ফাইলটা এডিটরে খুলে নিজে ভুলগুলো খোঁজার চেষ্টা করুন।

**২.১ লেবেল ছাড়া ইনপুট**

```powershell
.\venv\Scripts\python.exe -c "import json; from app.fixer.fixer import fix_page; print(json.dumps(fix_page('test_pages/missing-label.html'), indent=2))"
```

✅ `label` সমস্যা, `aria-label` যোগ, status `verified`

**২.২ মিশ্র সমস্যা (তিন কৌশলই একসাথে)**

```powershell
.\venv\Scripts\python.exe -c "import json; from app.fixer.fixer import fix_page; print(json.dumps(fix_page('test_pages/mixed.html'), indent=2))"
```

✅ `color-contrast` (deterministic, নতুন রঙ ও ratio), `html-has-lang` (deterministic, `needs_review: true`), `label` (llm), `heading-order` (`manual_review`)

**২.৩ আইকন-বাটন, লিংক, ড্রপডাউন, ছবি**

```powershell
.\venv\Scripts\python.exe -c "import json; from app.fixer.fixer import fix_page; print(json.dumps(fix_page('test_pages/llm-rules.html'), indent=2))"
```

✅ `image-alt`, `button-name`, `select-name`, `link-name`। খেয়াল করুন AI-এর দেওয়া নাম অর্থপূর্ণ কিনা (যেমন বাটনে "Close", লিংকে "Cart")।

**২.৪ ফাঁকা ছবি চেনা**

```powershell
.\venv\Scripts\python.exe -c "import json; from app.fixer.fixer import fix_page; print(json.dumps(fix_page('test_pages/vision.html'), indent=2))"
```

✅ `#spacer` (এক রঙের ফাঁকা ছবি) পায় `alt=""`, AI ছাড়াই। `#shapes` এর alt AI আশেপাশের লেখা দেখে আন্দাজ করে; **AI ছবিটা দেখতে পায় না** (এটা বর্তমান সীমাবদ্ধতা)।

> AI-এর উত্তর প্রতিবার একটু আলাদা হতে পারে। কোনো ফিক্স `not_verified` বা `fix_generation_failed` হলে `detail` পড়ুন।

---

## লেভেল ৩: API

খুলুন: http://127.0.0.1:8000/docs → **POST /scan** → **Try it out**। বডি বদলে **Execute** চাপুন।

| # | বডি | প্রত্যাশিত কোড |
|---|---|---|
| ৩.১ | `{"url": "https://example.com"}` | 200, রিপোর্ট |
| ৩.২ | `{"url": "ftp://example.com"}` | 422 (শুধু http/https) |
| ৩.৩ | `{}` | 422 (url নেই) |
| ৩.৪ | `{"url": "http://127.0.0.1/"}` | 422 (ভেতরের ঠিকানা) |
| ৩.৫ | `{"url": "http://169.254.169.254/"}` | 422 (cloud metadata ঠিকানা) |
| ৩.৬ | `{"url": "http://nonexistent.invalid/"}` | 422 (host পাওয়া যায়নি) |

৩.৪ ও ৩.৫ হলো **SSRF সুরক্ষা**: কেউ যেন এই টুল দিয়ে আপনার ভেতরের নেটওয়ার্কে ঢুকতে না পারে। public পেজ থেকে ভেতরের ঠিকানায় redirect-ও আটকানো হয়, তবে সেটা হাতে টেস্ট করতে নিজের একটা public সার্ভার লাগে, তাই এই গাইডে নেই।

---

## লেভেল ৪: সেটিংস ও সীমা

প্রতিটা টেস্টের ধরন: প্রথম টার্মিনালে `Ctrl+C` দিয়ে সার্ভার বন্ধ → ভ্যারিয়েবল সেট → সার্ভার চালু (০.৩) → টেস্ট → বন্ধ করে ভ্যারিয়েবল মুছুন।

**৪.১ একসাথে বেশি স্ক্যান (429)**

```powershell
$env:MAX_CONCURRENT_SCANS="1"
```

দুটো ব্রাউজার ট্যাবে UI থেকে প্রায় একসাথে স্ক্যান দিন।
✅ দ্বিতীয়টা "Request failed: The server is busy..."

```powershell
Remove-Item Env:MAX_CONCURRENT_SCANS
```

**৪.২ পেজ লোড না হওয়া (504)**

```powershell
$env:PAGE_LOAD_TIMEOUT_S="1"
```

`https://www.wikipedia.org` স্ক্যান করুন।
✅ সাধারণত "The page didn't load"। নেটওয়ার্ক খুব দ্রুত হলে সফলও হতে পারে।

```powershell
Remove-Item Env:PAGE_LOAD_TIMEOUT_S
```

**৪.৩ ভুল API key**

```powershell
$env:LLM_API_KEY="wrong-key"
```

`www.w3.org/WAI/demos/bad/before/home.html` স্ক্যান করুন।
✅ "The scan failed upstream" (502)। টার্মিনাল লগে কারণ লেখা থাকে।

```powershell
Remove-Item Env:LLM_API_KEY
```

**৪.৪ রিস্টার্ট ছাড়া `.env` বদল**

শর্ত: এই টার্মিনালে `LLM_API_KEY` বা `LLM_MODEL` ভ্যারিয়েবল সেট থাকা চলবে না। সার্ভার চালু রেখেই `.env` এর `LLM_MODEL` লাইনের বর্তমান মানটা লিখে রাখুন (লাইন না থাকলে নতুন যোগ করুন), মান বদলে `no-such-model` করে সেভ করুন, তারপর ৪.৩ এর পেজ স্ক্যান করুন।
✅ AI-নির্ভর ফিক্সগুলো `fix_generation_failed` হয় (অথবা provider পুরো স্ক্যান ফিরিয়ে দেয়)। আগের মানটা ফিরিয়ে দিয়ে (নতুন যোগ করা হলে লাইনটা মুছে) সেভ করে আবার স্ক্যান করলে ঠিক হয়, রিস্টার্ট ছাড়াই।

এটা শুধু `LLM_API_KEY`, `LLM_BASE_URL`, `LLM_MODEL`, `LLM_TIMEOUT` এর জন্য। বাকি সেটিংস বদলালে সার্ভার রিস্টার্ট লাগে।

**৪.৫ অন্য সেটিংস (দ্বিতীয় টার্মিনালে)**

একটা ভ্যারিয়েবল সেট করুন, লেভেল ২.২ এর কমান্ড চালান, ফল দেখুন, তারপর মুছুন।

| সেট করুন | যা বদলাবে |
|---|---|
| `$env:DEFAULT_PAGE_LANG="bn"` | `html-has-lang` ফিক্সে `lang="bn"` |
| `$env:SANITY_CHECK="0"` | AI ফিক্সে `llm_validated: false` (self-check বন্ধ) |
| `$env:SCAN_TIME_BUDGET_S="0"` | `violations_processed: 0` (সময়সীমা শেষ) |

মুছতে: `Remove-Item Env:নাম`

---

## লেভেল ৫: ব্যাচ স্ক্যান, অটো টেস্ট, Docker

**৫.১ ব্যাচ স্ক্যান** (সার্ভার চালু থাকা অবস্থায়, দ্বিতীয় টার্মিনালে)

```powershell
.\venv\Scripts\python.exe run_batch_scan.py
```

✅ তিনটি সাইট স্ক্যান হয়, রিপোর্ট `results/` ফোল্ডারে জমা হয়।

**৫.২ অটোমেটেড টেস্ট**

```powershell
.\venv\Scripts\python.exe -m pytest -q
```

✅ `70 passed`

```powershell
.\venv\Scripts\python.exe -m ruff check .
```

✅ `All checks passed!`

**৫.৩ Docker** (আগে লোকাল সার্ভার বন্ধ করুন, Docker Desktop চালু রাখুন)

```powershell
docker compose up --build -d
```

✅ http://127.0.0.1:8000 এ একই UI। `docker compose ps` এ কিছুক্ষণ পরে `healthy`।

```powershell
docker compose down
```

---

## জানা সীমাবদ্ধতা (এগুলো বাগ ভাববেন না)

- এক স্ক্যানে সর্বোচ্চ ২০টা সমস্যা প্রসেস হয়।
- iframe বা shadow DOM এর ভেতরের এলিমেন্ট `manual_review`।
- AI ছবি দেখতে পায় না।
- UI তে `error` status আর 429 এর আলাদা সুন্দর লেবেল নেই।
- লগইন বা অথেন্টিকেশন নেই; সার্ভার শুধু নিজের মেশিনের জন্য।
- ফ্রি API key তে rate limit পড়লে স্ক্যান ধীর হয় বা কিছু ফিক্স ব্যর্থ হয়।

## চেকলিস্ট

- [ ] লেভেল ০: চালু হয়েছে
- [ ] লেভেল ১: ওয়েব UI
- [ ] লেভেল ২: টেস্ট পেজ
- [ ] লেভেল ৩: API ও সুরক্ষা
- [ ] লেভেল ৪: সেটিংস ও সীমা
- [ ] লেভেল ৫: ব্যাচ, অটো টেস্ট, Docker
