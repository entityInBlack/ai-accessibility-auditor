# Render-এ AccessPilot ডিপ্লয়

## বর্তমান অবস্থা (১৭ ডিসেম্বর ২০২৬)

**লাইভ লিংক:** https://ai-accessibility-auditor-c1uu.onrender.com

| ধাপ | অবস্থা |
|---|---|
| কোড commit | ✅ |
| নিজের private GitHub রিপোতে push | ✅ |
| Render-এ sign-in ও GitHub সংযোগ | ✅ |
| Web Service তৈরি ও ডিপ্লয় (Free) | ✅ প্রথম বিল্ড প্রায় ২ মিনিট |
| লাইভ অ্যাপ যাচাই | ✅ নিচে ফলাফল |

রিপো: https://github.com/entityInBlack/ai-accessibility-auditor (private, branch `main`)

---

## ধাপ ১: কোড GitHub-এ তোলা

কোডটা প্রথমে টিমমেটের রিপো থেকে নেওয়া। তাই লোকালে দুটো রিমোট:

| রিমোট | কার | কাজ |
|---|---|---|
| `origin` | আপনার | এখানে push হয়, Render এখান থেকে বিল্ড করে |
| `upstream` | টিমমেটের | শুধু নতুন বদল আনার জন্য |

`.env` (API key) Git-এ যায় না।

## ধাপ ২: Render-এ sign-in ও GitHub সংযোগ

1. https://dashboard.render.com এ Google (Gmail) দিয়ে sign-in করা হয়েছে। ফ্রি প্ল্যানে card লাগেনি।
2. **New → Web Service → Git Provider → GitHub** চাপলে অনুমতির popup আসে।
3. অনুমতিতে **Only select repositories** বেছে শুধু `ai-accessibility-auditor` দিতে হয়।

## ধাপ ৩: Web Service তৈরি

| ঘর | মান |
|---|---|
| Name | `ai-accessibility-auditor` |
| Language | `Docker` (নিজে থেকে ধরেছে) |
| Branch | `main` |
| Region | `Singapore` |
| Compute | **Free ($0)**। সাবধান: ডিফল্টে $7-এর প্ল্যান বাছা থাকে |
| Health Check Path | `/health` |

**Environment Variables:**

| Key | Value |
|---|---|
| `PORT` | `8000` |
| `LLM_MODEL` | `openai/gpt-oss-120b` |
| `LLM_API_KEY` | Groq key (নিজে paste করতে হয়, `gsk_` দিয়ে শুরু) |

তারপর **Deploy web service**।

## ধাপ ৪: লাইভ যাচাইয়ের ফলাফল

| পরীক্ষা | ফল |
|---|---|
| `/health`, UI, `/docs` | ✅ 200 |
| `ftp://`, খালি বডি, অচেনা host | ✅ 422 |
| `127.0.0.1`, `10.0.0.1`, `169.254.169.254` | ✅ 422 (আটকেছে) |
| `https://example.com` স্ক্যান | ✅ প্রায় ৯ সেকেন্ড, ৯টা (সবই manual review) |
| W3C demo পেজ স্ক্যান | ✅ শেষ হয়েছে, মাঝপথে সংযোগ কাটেনি। ৬৭টার ১৩টা প্রসেস, ২টা verified, ১১টা Fix failed |
| Severity ও status ফিল্টার, Theme | ✅ |

**১১টা Fix failed কেন:** Groq ফ্রি key-তে `openai/gpt-oss-120b` এর সীমা **দিনে ১০০ request**, আর পরীক্ষার সময় সেটা শেষ ছিল। প্রতি AI ফিক্সে ২টা request লাগে, অর্থাৎ দিনে প্রায় ৫০টা ফিক্স। সীমা ধীরে ধীরে ফেরে (প্রায় ১৪ মিনিটে ১টা)।

**অটো-সুইচ (এখন চালু):** `gpt-oss-120b` এর সীমা শেষ হলে অ্যাপ নিজে থেকে `gpt-oss-20b`, তারপর `qwen3.8-27b` ব্যবহার করে (প্রতিটার আলাদা দিনে ১০০ request)। সব শেষ হলে UI তে কোটা শেষ হওয়ার নোটিশ দেখায়। অন্য কোম্পানির ফ্রি key (`GEMINI_API_KEY`, `OPENROUTER_API_KEY` ইত্যাদি) যোগ করলে সেগুলোতেও যায়; দেখুন [ALL_FREE_AI_MODEL_INTEGRATION.md](ALL_FREE_AI_MODEL_INTEGRATION.md)। Groq-এ এটা ডিফল্ট, Render-এ কিছু যোগ করতে হয় না। অন্য তালিকা চাইলে `LLM_FALLBACK_MODELS`, বন্ধ করতে `none`।

**আরও কোটা বাঁচাতে** (Render → **Environment**):
- `SANITY_CHECK` = `0`: প্রতি ফিক্সে ১টা request লাগে, তবে AI-এর self-check বাদ যায়।

**যাচাই হয়নি:** লাইভে redirect সুরক্ষা আর একসাথে অনেক স্ক্যানের সীমা (429)। Copy ও Download বাটন লাইভে আলাদা করে পরীক্ষা হয়নি, লোকালে হয়েছে।

---

## আপডেট করবেন কীভাবে

লোকালে বদলান, টেস্ট করুন, তারপর:

```powershell
git add <বদলানো ফাইল>
```

```powershell
git commit -m "কী বদলালেন"
```

```powershell
git push
```

push করলেই Render নতুন করে ডিপ্লয় করে (Auto-Deploy)। শুধু ডকুমেন্ট বদলালে commit মেসেজে `[skip render]` লিখলে ডিপ্লয় হয় না।

টিমমেটের নতুন বদল আনতে:

```powershell
git pull upstream main
```

## ফ্রি প্ল্যানের সীমা

- ৫১২ MB RAM, ০.১ CPU।
- ১৫ মিনিট কেউ না এলে ঘুমিয়ে যায়; পরের বার খুলতে প্রায় ১ মিনিট।
- মাসে ৭৫০ ঘণ্টা।
- অ্যাপে login নেই, তাই লিংক সবাইকে দেবেন না।

## সমস্যা হলে

| লক্ষণ | দেখুন |
|---|---|
| বিল্ড ফেল | Render-এর **Logs** ট্যাব |
| "The AI provider is unavailable" | `LLM_API_KEY` ঠিক আছে কিনা |
| অনেক "Fix failed" | Groq কোটা শেষ কিনা |
| অ্যাপ রিস্টার্ট হচ্ছে | **Events** পেজে out of memory |
| অল্প কিছু সমস্যা প্রসেস হচ্ছে | ধীর CPU-তে ২৪০ সেকেন্ডের সময়সীমা শেষ; `SCAN_TIME_BUDGET_S` বাড়ান |
