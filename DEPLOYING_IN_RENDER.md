# Render-এ AccessPilot ডিপ্লয়

## বর্তমান অবস্থা

| ধাপ | অবস্থা |
|---|---|
| কোড commit | ✅ হয়েছে |
| নিজের private GitHub রিপোতে push | ✅ হয়েছে |
| Render-এ sign-in | ⬜ বাকি |
| Web Service তৈরি ও ডিপ্লয় | ⬜ বাকি |
| লাইভ অ্যাপ যাচাই | ⬜ বাকি |

রিপো: https://github.com/entityInBlack/ai-accessibility-auditor (private, branch `main`)

---

## ধাপ ১: কোড GitHub-এ তোলা (করা হয়ে গেছে)

কোডটা প্রথমে টিমমেটের রিপো থেকে নেওয়া। তাই লোকালে দুটো রিমোট রাখা হয়েছে:

| রিমোট | কার | কাজ |
|---|---|---|
| `origin` | আপনার | এখানে push হয়, Render এখান থেকে বিল্ড করে |
| `upstream` | টিমমেটের | শুধু নতুন বদল আনার জন্য |

`.env` (API key) Git-এ যায় না।

## ধাপ ২: Render-এ sign-in

1. https://dashboard.render.com খুলুন।
2. **GitHub** বাটন দিয়ে sign-in করুন (অ্যাকাউন্ট না থাকলে এখানেই তৈরি হবে)।
3. ফ্রি প্ল্যানে card দেওয়ার দরকার হওয়ার কথা না। card চাইলে থামুন।

## ধাপ ৩: Web Service তৈরি

1. **New → Web Service**
2. **Git Provider** থেকে GitHub সংযোগ দিন। অনুমতি দেওয়ার সময় **Only select repositories** বেছে শুধু `ai-accessibility-auditor` দিন।
3. রিপোটা বেছে নিন, তারপর এভাবে পূরণ করুন:

| ঘর | মান |
|---|---|
| Name | `accesspilot` (নেওয়া থাকলে অন্য নাম) |
| Language | `Docker` |
| Branch | `main` |
| Region | `Singapore` (ঢাকার কাছে) |
| Instance Type | **Free** |

4. **Environment Variables**:

| Key | Value |
|---|---|
| `LLM_API_KEY` | আপনার Groq key (নিজে paste করবেন) |
| `LLM_MODEL` | `openai/gpt-oss-120b` |
| `PORT` | `8000` |

ঐচ্ছিক: `SANITY_CHECK` = `0` দিলে AI কল অর্ধেক হয়, কোটা বাঁচে।

5. **Advanced → Health Check Path**: `/health`
6. **Deploy Web Service** চাপুন। প্রথম বিল্ডে কয়েক মিনিট লাগবে।

## ধাপ ৪: যাচাই

`https://<আপনার-নাম>.onrender.com` এ:

1. `/health` খুললে `{"status":"ok"}`
2. হোম পেজে UI দেখা যায়
3. `https://example.com` স্ক্যান করলে রিপোর্ট আসে
4. `http://127.0.0.1` দিলে "That URL can't be scanned"
5. `https://www.w3.org/WAI/demos/bad/before/home.html` স্ক্যান করুন। এটা ৪–৫ মিনিটের স্ক্যান; মাঝপথে সংযোগ কেটে যায় কিনা দেখুন।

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

Auto-Deploy চালু থাকলে (ডিফল্ট) push করলেই Render নতুন করে ডিপ্লয় করে।

টিমমেটের নতুন বদল আনতে:

```powershell
git pull upstream main
```

## ফ্রি প্ল্যানের সীমা

- ৫১২ MB RAM, ০.১ CPU। লোকাল Docker-এ একই সীমায় (নকল AI দিয়ে) W3C demo পেজে সর্বোচ্চ প্রায় ২৮০ MB লেগেছে।
- ১৫ মিনিট কেউ না এলে ঘুমিয়ে যায়; পরের বার খুলতে প্রায় ১ মিনিট।
- মাসে ৭৫০ ঘণ্টা।
- Groq ফ্রি key-এর request সীমা আলাদা। অনেক "Fix failed" দেখলে আগে কোটা ভাবুন।
- অ্যাপে login নেই, তাই লিংক সবাইকে দেবেন না।

## সমস্যা হলে

| লক্ষণ | দেখুন |
|---|---|
| বিল্ড ফেল | Render-এর **Logs** ট্যাব |
| "The AI provider is unavailable" | `LLM_API_KEY` ঠিক আছে কিনা |
| অ্যাপ রিস্টার্ট হচ্ছে | লগে `Out of memory`; ছোট পেজ দিয়ে চেষ্টা করুন |
| অল্প কিছু সমস্যা প্রসেস হচ্ছে | ধীর CPU-তে সময়সীমা শেষ; `SCAN_TIME_BUDGET_S` বাড়ান |
