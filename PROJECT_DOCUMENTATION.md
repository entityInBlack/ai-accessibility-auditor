# AccessPilot — Project Documentation

2026-12-14 · Author: project owner · Source: existing codebase at commit `60ece49` (Initial commit)

## Overview

AccessPilot is an AI-powered web accessibility auditor. It loads a public web page in a headless browser, scans it with axe-core against WCAG 2 A/AA rules, asks an LLM to propose a fix for each violation, applies that fix to the live DOM, re-scans the element to check the violation is really gone, and returns a JSON report of verified fix suggestions. It is aimed at developers and QA engineers who want a concrete, per-page remediation list rather than a raw violation dump. Scope: v1 internal tool, single-node, single-page-at-a-time, no persistence.

| Layer | Choice | Why |
| --- | --- | --- |
| Language | Python 3.12+ | The browser-automation and accessibility-ecosystem tooling (Playwright, axe-core) is Python-first |
| Frontend / UI | Static HTML/CSS/JS single file (`app/static/index.html`) | Served directly by FastAPI, no build step, no framework to keep in sync |
| Backend / API framework | FastAPI + Pydantic v2 + Uvicorn | Request validation and the auto-generated `/docs` come for free |
| Browser automation | Playwright (headless Chromium) | Needed to render the page, mutate the DOM, and re-audit it in place |
| Accessibility engine | axe-core via `axe-playwright-python` | Mature rule set; already knows how to scope a run to one element |
| AI model / provider | Any OpenAI-compatible `/chat/completions` API (`requests`); default Groq `openai/gpt-oss-20b` | Swappable by env var, so no provider SDK is locked in |
| Image handling | Pillow | Detects single-colour images so they can be marked decorative (`alt=""`) |
| Config | `python-dotenv` (`.env`) | Local secrets stay out of the repo |
| Testing | pytest, httpx, ruff | No network access or LLM key needed to run the suite |
| Packaging / deployment | Docker + Docker Compose | One image with Chromium bundled; non-root, resource-limited, published on `127.0.0.1` only |

## Product Requirements (PRD)

### Problem

Accessibility scanners (axe, Lighthouse, Pa11y) report violations but stop there: the developer is left to work out the actual code change for each one, and any hand-written fix is never proven to have worked. Existing AI-based tools propose a patch but rarely verify it against the live page, so a suggestion that looks right can still leave the violation in place.

### Goal

Deliver, for any public page, a report in which every suggested fix has been applied to the real page and confirmed by a re-scan that the violation is gone.

### Goals

- Scan any public `http(s)` page against WCAG 2 A/AA rules and report every violating element found, with the axe rule id and the dotted WCAG criterion.
- Automatically fix a defined set of fixable rules (missing form labels, icon-only buttons and links, image alt text, colour contrast, missing page language) and verify each fix by re-auditing that element.
- Never report a fix as working unless a re-scan of that element confirms it: a fix that does not clear the rule, or that introduces a new violation on the element, is reverted and reported as `not_verified`.
- Complete a scan of a typical public page within 240 s and a page-load within 120 s, both configurable.
- Run with no authentication and no database, as a single Docker container published on `127.0.0.1:8000`.

### Non-goals (v1)

- Writing any change back to the audited website or its repository. Output is a report only.
- Persisting scans, reports, or user accounts. There is no database.
- Multi-page or whole-site crawling, authenticated page scanning, or sitemap support.
- Fixing page-structure issues (heading order, landmarks, document title) automatically. These are reported for manual review.
- Vision-based alt text. The code path exists but is disabled by default (`SUPPORTS_IMAGES = False`).
- Keyboard- and focus-order auditing, and fixes inside iframes or shadow DOM.
- Multi-user operation. There is no authentication and no per-user rate limiting.

### Users

- **Web developer:** runs an audit on a page they are working on and gets a per-element fix list to apply in their own source code.
- **QA / accessibility reviewer:** uses the JSON report to track which violations remain and which were proven fixable.
- **Project owner / operator:** runs the service locally or in Docker, configures the LLM provider through `.env`, and reads the server logs when a scan fails.

### User stories

1. As a web developer, I can submit a public page URL and get a JSON report listing every violation with its WCAG criterion, severity, original HTML, and a suggested fix, so that I know exactly what to change.
2. As a web developer, I can see for each suggested fix whether it was verified on the live page, so that I can trust a fix I apply and ignore one that was not proven.
3. As a web developer, I can get the original HTML next to the proposed fix for each violation, so that I can match the report to my own source code.
4. As a web developer, I can see page-structure violations with axe's own guidance and a link to its documentation, so that I know what to fix by hand.
5. As a web developer, I can run an audit from the web UI and filter the results by fix status and by severity, so that I can focus on what matters.
6. As a web developer, I can download the whole report as JSON, so that I can attach it to an issue or process it with a script.
7. As a reviewer, I can be told that a fix introduced a new problem, so that I do not apply a change that trades one violation for another.
8. As a reviewer, I can be told that a fix could not be verified because the re-scan failed, so that I know the status is unknown rather than bad.
9. As an operator, I can start the whole service with `docker compose up --build` and have it healthy on `127.0.0.1:8000`, so that no local Python setup is needed.
10. As an operator, I can point the tool at any OpenAI-compatible LLM by changing three environment variables, so that I am not locked to one provider.
11. As an operator, I can submit a URL that resolves to an internal or private address and get a clear `422` rejection, so that the scanner cannot be used to reach internal services.
12. As an operator, I can have extra scans rejected with `429` while the server is already busy, so that one client cannot exhaust the machine.

### Features by priority

| Priority | Feature |
| --- | --- |
| P0 | `POST /scan` — scan a public URL and return the full JSON report |
| P0 | axe-core audit against WCAG 2 A/AA, violations sorted worst-first |
| P0 | Deterministic fixes for `color-contrast` and `html-has-lang` |
| P0 | LLM attribute fixes for `label`, `select-name`, `button-name`, `link-name`, `image-alt` |
| P0 | Apply-then-verify loop with automatic revert of a fix that fails |
| P0 | SSRF guard before the scan and on every request the page makes |
| P0 | `GET /health` and the web UI at `/` |
| P1 | LLM element-mode fixes for other fixable rules, with tag and inner-content guards |
| P1 | Second self-check LLM call per violation (`SANITY_CHECK`) |
| P1 | Manual-review reporting with axe's guidance for structure rules |
| P1 | Decorative-image detection (`alt=""`) for single-colour images |
| P1 | Concurrency limit, scan time budget, and page-load timeout, all configurable |
| P2 | Vision-based alt text (`SUPPORTS_IMAGES`) |
| P2 | Batch scanning helper script writing reports to `results/` |
| P2 | Progress streaming instead of one long synchronous request |

### Success metrics

- 100 % of elements axe reports as violating are counted: `total_violations_found` equals the number of violating nodes in the axe result, and `violations_processed` equals the number of elements actually processed (20 max).
- 0 fixes reported `verified` unless a re-scan of that element returned neither the original rule nor a new one. Enforced by `_decide` in `app/fixer/fixer.py` and covered by `RescanTests`.
- 100 % of fixes that fail verification are reverted: the DOM state is restored by `window.__ap_undo` in every failure path.
- A typical public page scan completes within the 240 s budget and a page load within 120 s (`PAGE_LOAD_TIMEOUT_S`).
- The API returns `422` for every URL that resolves to a non-public address, and aborts every in-page request to such an address.
- The test suite passes with 51 tests and `ruff check .` reports no findings.
- The Docker image builds and the container reports `{"status": "ok"}` from `/health`.

## Software Requirements (SRS)

### Functional requirements

| ID | Requirement |
| --- | --- |
| FR-1 | The system shall accept a scan request on `POST /scan` with a JSON body `{"url": "..."}` and shall reject any URL whose scheme is not `http` or `https`, that has no host, or that is longer than 2048 characters, answering `422` with `{"error": "..."}`. |
| FR-2 | The system shall resolve the hostname of the target URL before scanning and shall reject it with `422` unless every resolved address is a public, globally routable address, unwrapping IPv4-mapped IPv6 addresses and excluding loopback, private, link-local (including `169.254.169.254`), reserved, and multicast ranges. |
| FR-3 | The system shall pass every request the scanned page makes — redirects, scripts, images, frames — through the same address check, abort any request to a non-public address, and report the scan as `422`. |
| FR-4 | The system shall load the target page with a `networkidle` wait and a timeout of `PAGE_LOAD_TIMEOUT_S` seconds (default 120), and shall answer `504` with a message naming that limit when the page does not load in time. |
| FR-5 | The system shall run axe-core on the rendered DOM and shall report the WCAG 2 A/AA violations found, each with its rule id, the dotted WCAG criterion (e.g. `1.4.3`), the severity, the selector, and the original HTML. |
| FR-6 | The system shall sort violations by severity (`critical`, `serious`, `moderate`, `minor`) and then by numeric WCAG criterion, and shall process at most `MAX_VIOLATIONS_PROCESSED` (20) elements per scan while still reporting the full count as `total_violations_found`. |
| FR-7 | The system shall stop processing further elements once `SCAN_TIME_BUDGET_S` seconds (default 240) have elapsed since the scan started. |
| FR-8 | The system shall compute the fix for `color-contrast` in code, without calling the LLM, by finding the nearest color to black or white that meets axe's required contrast ratio, and shall report the before/after ratio in the explanation. |
| FR-9 | The system shall compute the fix for `html-has-lang` in code as `lang="<DEFAULT_PAGE_LANG>"` (default `en`) and shall mark that fix `needs_review` because the language is an assumption. |
| FR-10 | The system shall ask the LLM for an attribute value for `label`, `select-name`, `button-name`, `link-name` and `image-alt`, using the element HTML, the axe rule help, the WCAG criterion, and the surrounding page context, and shall reject a value that is empty, longer than 150 characters, or contains markup. |
| FR-11 | The system shall map the LLM's word `decorative` for an `alt` attribute to the empty string, and shall mark a single-colour image as decorative in code without calling the LLM. |
| FR-12 | The system shall ask the LLM for a replacement element for other fixable rules, and shall reject and revert the fix if the element's tag changes, if the selector no longer matches exactly one element, or if the element's inner content changes. |
| FR-13 | The system shall validate any HTML the LLM returns by rejecting `script`, `style`, `iframe`, `object`, `embed`, `link`, `meta` and `base` tags, `on*` event-handler attributes, and `javascript:` or `data:text/html` URLs. |
| FR-14 | Unless `SANITY_CHECK=0`, the system shall make a second LLM call per violation asking whether the proposed fix plausibly resolves the issue, and shall record the answer as `llm_validated`. |
| FR-15 | The system shall apply the fix to the live DOM and then re-run axe-core scoped to that one element, and shall report the fix as `verified` only if the original rule no longer fires on it and no new rule fires on it. |
| FR-16 | The system shall revert any fix that does not satisfy FR-15, and shall report it as `not_verified` with a `detail` naming the reason (`'rule' still fires on the element`, `fix introduced: [...]`, or `could not re-run the audit to verify the fix`). |
| FR-17 | The system shall treat a verification rescan that errors as `not_verified`, never as `verified`. |
| FR-18 | The system shall report page-structure rules (heading order, landmarks, document title, `tabindex`, `frame-title` and the other rules in `MANUAL_RULES`) as `manual_review` with axe's help text and help URL, and shall not attempt a fix. |
| FR-19 | The system shall not attempt an automatic fix on an element inside an iframe or shadow DOM, and shall report it as `manual_review` explaining why. |
| FR-20 | The system shall not attempt an LLM fix on a document-level violation (`html`, `body`), and shall report it as `manual_review`. |
| FR-21 | The system shall continue with the remaining elements when one element cannot be processed, and shall report that element with status `error`, unless the failure is an LLM-availability failure, which shall abort the scan with `502`. |
| FR-22 | The system shall allow at most `MAX_CONCURRENT_SCANS` (default 1) scans to run at once and shall answer further requests with `429` and a `Retry-After: 30` header, releasing the slot when the scan ends, including on failure. |
| FR-23 | The system shall return `502` with a generic message when the LLM provider is unreachable, misconfigured, or rejects the API key, and shall not include the provider's detail in the response body. |
| FR-24 | The system shall serve the web UI at `GET /` and a health response `{"status": "ok"}` at `GET /health`. |
| FR-25 | The system shall read `LLM_API_KEY`, `LLM_BASE_URL`, `LLM_MODEL` and `LLM_TIMEOUT` from the environment at call time, so that a `.env` file created or edited after the process started takes effect without a restart. |
| FR-26 | The system shall move to the next configured model when the current one is rate limited, busy (`500`, `502`, `503`, `504`), times out or cannot be reached. Within one request, every ready model shall get a turn before one that already failed is tried again. A rate limit that names no `Retry-After` shall rest the model for 10 s, doubling up to 60 s while it keeps refusing. With no other model ready, it shall retry up to 3 times on `429`, `500`, `502`, `503` and `504`, honoring `Retry-After` and capping the wait at 10 s. It shall not retry a `401` or `403` from the main model. |
| FR-27 | The system shall send images to the provider as `image_url` content parts carrying a base64 data URL, and shall send a plain-text prompt when there are no images. |
| FR-28 | The system shall save one JSON report per site to `results/<sanitized-host>.json` when run through `run_batch_scan.py`. |

### Non-functional requirements

| Area | Requirement |
| --- | --- |
| Performance | A page load is abandoned after `PAGE_LOAD_TIMEOUT_S` seconds (default 120); a scan stops processing new elements after `SCAN_TIME_BUDGET_S` seconds (default 240); at most 20 elements are processed per scan. |
| Reliability | LLM calls move to the next model on rate limits, transient 5xx responses and timeouts, and retry 3 times with a capped backoff when no other model is ready; a failed verification rescan degrades to `not_verified` instead of a wrong `verified`; one unprocessable element does not abort the scan. |
| Security | The target URL is resolved and rejected unless every address is globally routable, and every request the page makes is checked by the same guard; the LLM's returned HTML is parsed and rejected if it contains script-like tags, event handlers, or `javascript:` URLs; error responses carry generic messages and details go to the server log only. |
| Privacy | The system stores nothing: no database, no scan history, no per-user data. The LLM provider receives the violating element's HTML, a short slice of its surrounding context, and the axe rule metadata for that element. |
| Scalability | One process, `MAX_CONCURRENT_SCANS` concurrent scans (default 1). Horizontal scaling is out of scope for v1. |
| Observability | Failures are logged through the `accesspilot` logger with the offending URL or selector; the log is the only place provider detail appears. |
| Maintainability | `ruff check .` reports no findings; the 51-test suite runs offline, without an LLM key. |
| Portability | Runs on Linux, macOS, and Windows (Python 3.12+); the Docker image is `linux/amd64`-family with Chromium bundled and needs no host Playwright install. |
| Accessibility | The web UI provides a skip link, labelled controls, `aria-live` regions for progress and result counts, keyboard-operable filters, and light and dark themes. |
| Deployment | The container runs as a non-root user, is limited to 2 GB memory and 2 CPUs, has a 1 GB `/dev/shm`, restarts unless stopped, publishes only `127.0.0.1:8000`, and reports healthy through a `/health` check every 15 s. |

### Data model

Not applicable: the system has no database and no persistent entities. A scan's report is an in-memory dictionary returned as JSON and never written by the API itself. (`run_batch_scan.py` writes the returned report to `results/<host>.json` as a file, outside the data model.)

### Other stored state

| Key / path pattern | Purpose | Lifetime |
| --- | --- | --- |
| `.env` | LLM API key and configuration overrides, loaded by `python-dotenv` | Until deleted; git-ignored and excluded from the Docker image |
| `results/*.json` | Reports written by `run_batch_scan.py` | Until deleted; git-ignored |
| `~/.cache/ms-playwright/` | Chromium build downloaded by `playwright install` | Until deleted; `/ms-playwright` inside the image |
| `venv/` | Local virtual environment | Until deleted; git-ignored |
| `__pycache__/`, `.pytest_cache/`, `.ruff_cache/` | Tool caches | Auto-managed; git-ignored |

### Interfaces

**HTTP API**

| Method | Path | Purpose | Success |
| --- | --- | --- | --- |
| `GET` | `/` | Serve the web UI | `200` + the static HTML page |
| `GET` | `/health` | Liveness check | `200` + `{"status": "ok"}` |
| `GET` | `/usage` | The model being asked, calls, time, limit left and one summary per scan | `200` + JSON; scanned host names, but no key, full URL or page text |
| `POST` | `/scan` | Run the full scan/fix/verify pipeline | `200` + the report object |

Request body: `{"url": "https://example.com"}`. Report shape:

```json
{
  "url": "https://example.com",
  "wcag_level": "AA",
  "total_violations_found": 34,
  "violations_processed": 20,
  "violations": [
    {
      "issue_type": "image-alt",
      "wcag_criterion": "1.1.1",
      "selector": "img.hero-banner",
      "severity": "critical",
      "original_html": "<img src=\"hero.jpg\">",
      "fix": {
        "fix_code": "alt=\"Team collaborating in office\"",
        "explanation": "Added descriptive alt text summarizing the image content.",
        "llm_validated": true,
        "rescan_validated": true,
        "status": "verified",
        "needs_review": true
      }
    }
  ]
}
```

Errors use one shape: `{"error": "..."}`. Status codes: `422` (malformed URL, non-public address), `429` (server busy, with `Retry-After: 30`), `502` (LLM unavailable or unexpected failure), `504` (page did not load in time).

**Screens / pages**

| Screen | Purpose | Main actions | Reached from |
| --- | --- | --- | --- |
| Audit form | Start a scan | Type a URL, click **Run audit**, click an example chip (example.com, news.ycombinator.com, wikipedia.org), toggle the theme | `GET /` |
| Progress panel | Show that a scan is running | Elapsed timer, estimated step list, **Cancel** (aborts the fetch) | After submitting the form |
| Error panel | Show a failure | Read the message | On a non-200 response |
| Results view | Show and filter the report | Filter by fix status, filter by severity, copy any code block, **Download JSON** | On a 200 response |

**CLI commands / public API**

| Command or function | Purpose | Output |
| --- | --- | --- |
| `python -m uvicorn app.main:app --reload` | Start the API and UI | Server on `http://127.0.0.1:8000` |
| `python run_batch_scan.py` | Scan the sites in the `SITES` list and save each report | One JSON file per site in `results/`, plus a per-site summary line |
| `python run_batch_scan.py` (edited `SITES`) | Scan a chosen set of sites | Same, one file per site |
| `pytest` | Run the test suite | 51 passing tests |
| `ruff check .` | Lint | `All checks passed!` |
| `app.fixer.fixer.fix_page(target)` | Run the pipeline against a URL or a local file path | The report dictionary |

**External services**

| Service | Used for | When it fails |
| --- | --- | --- |
| Groq (or any OpenAI-compatible `/chat/completions` endpoint) | Proposing fix values and self-checking them | `502` with a generic message; the scan aborts. Rate limits, transient 5xx and timeouts move to the next model, or are retried when none is ready; `401`/`403` from the main model fail immediately. |
| The audited website | The page under test | A page that does not load in time gives `504`; a page that loads but is a bot-block or error page is audited as if it were real (a known v1 limitation). |
| DNS resolver | Resolving the target hostname | Unresolvable host → `422` "The host could not be resolved." |

### AI components

| Aspect | Detail |
| --- | --- |
| Task | Propose a concrete accessibility fix for one violating element: either one attribute value (`aria-label`, `alt`) or a replacement HTML element; then self-check that proposal. |
| Model / provider | `openai/gpt-oss-20b` on Groq by default. Any OpenAI-compatible endpoint works and is selected by `LLM_BASE_URL` / `LLM_MODEL`; no provider SDK is imported. |
| Input | The prompt carries the rule id, axe's help text, the WCAG criterion, the failure summary, the element's HTML (truncated to 800 characters), and a short slice of the surrounding page context. For the vision path, a base64 PNG of the element is attached as an `image_url` part. |
| Output | JSON with `{"fix_code", "explanation"}` for element mode, `{"value", "explanation"}` for attribute mode, `{"valid", "reason"}` for the self-check. Requested with `response_format: {"type": "json_object"}`. |
| Prompts | `app/fixer/generator.py`: `_build_fix_prompt`, `_build_attribute_prompt`, `_build_sanity_check_prompt`. Per-rule writing guidance lives in `app/fixer/rules.py` under `hint`. |
| Guardrails | Output HTML is parsed and rejected on script-like tags, `on*` attributes, or `javascript:`/`data:text/html` URLs. Attribute values are rejected when empty, over 150 characters, or containing markup. A replacement element is rejected when its tag changes, when the selector stops matching exactly one element, or when the inner content changes. Document-level and iframe/shadow-DOM targets are never handed to the model. The `decorative` sentinel word maps to `alt=""`. |
| Failure handling | `LLMUnavailable` (no key, `401`/`403`, connection error) aborts the scan with `502`. `LLMError` (bad JSON, unusable output, rejected HTML) downgrades that one element to `fix_generation_failed`. Calls retry up to 3 times with a capped backoff. |
| Evaluation | The offline suite mocks the provider and asserts prompt/response handling, safety rejection, and configuration reads. There is no live evaluation set of real pages and no measured fix-accuracy target — the suite verifies the mechanism, not the model's output quality. |
| Cost control | `SANITY_CHECK=0` halves the calls per violation; `MAX_VIOLATIONS_PROCESSED` caps the elements per scan; `SCAN_TIME_BUDGET_S` caps the scan; `LLM_TIMEOUT` caps each call (default 60 s). No response caching is implemented. |

### Constraints and assumptions

- The audited site must be publicly reachable. Internal and private addresses are refused by design.
- Chromium runs with `--no-sandbox` inside Docker (`CHROMIUM_NO_SANDBOX=1`), so the container boundary is what isolates untrusted page rendering. It is not run this way on a normal local machine.
- The service has no authentication and no per-user rate limiting; it is intended for local or demo use, behind a rate-limiting proxy if exposed.
- The LLM provider is assumed to return well-formed JSON matching the requested schema; the code validates and degrades rather than trusting it.
- `DEFAULT_PAGE_LANG` (default `en`) is an assumption about the page's real language, so language fixes are always marked `needs_review`.
- The LLM cannot see the image in v1 (`SUPPORTS_IMAGES = False`), so generated alt text is inferred from context and always marked `needs_review`.
- Only WCAG 2 A/AA rules are in scope; WCAG 2.2 AAA rules are not audited.

## Architecture and component connections

The service is a single synchronous request/response pipeline: the client posts a URL, FastAPI validates it and takes a concurrency slot, and the whole scan runs inside that one request — the browser loads the page, axe finds violations, each violation is fixed and re-audited in place, and the accumulated report is returned. There is no queue and no background worker, so the slow path (the LLM) sits directly on the request and is bounded by a per-call timeout, a per-scan time budget, a concurrency limit, and a 20-element cap. Nothing is persisted: the report lives in the request and dies with it.

```mermaid
flowchart LR
    client[Browser / curl / Postman] --> api[FastAPI app.main]
    api --> sec[app.security SSRF guard]
    api --> fixer[app.fixer.fixer pipeline]
    fixer --> pw[Playwright Chromium]
    fixer --> axe[axe-core]
    fixer --> rules[app.fixer.rules registry]
    fixer --> gen[app.fixer.generator]
    gen --> llm[app.fixer.llm client]
    llm --> provider[LLM provider]
    fixer --> wcag[app.fixer.wcag mapping]
```

Arrows show who calls whom. The whole service is one process (one container) with the browser and the LLM calls inside the request; it scales by running more copies behind a proxy, not by splitting the pipeline.

### Components

| Component | Responsibility | Talks to |
| --- | --- | --- |
| `app/main.py` | FastAPI app: request validation, SSRF pre-check, concurrency slot, error mapping, report serialization | `app.security`, `app.fixer.fixer` |
| `app/security.py` | Resolve a host and reject non-public addresses | Called by `app.main` and by the request guard |
| `app/fixer/fixer.py` | The pipeline: load, audit, sort, fix, verify, revert, report | `app.fixer.rules`, `app.fixer.generator`, `app.fixer.wcag`, `app.security`, Playwright, axe-core |
| `app/fixer/rules.py` | Registry mapping each axe rule to a strategy, a deterministic fixer, and a prompt hint; the WCAG contrast maths | Called by `app.fixer.fixer` and `app.fixer.generator` |
| `app/fixer/generator.py` | Builds prompts, calls the model, validates and cleans the output | `app.fixer.llm`, `app.fixer.rules` |
| `app/fixer/llm.py` | OpenAI-compatible chat client: config lookup, retries, backoff, JSON parsing, image parts | The LLM provider |
| `app/usage.py` | Counts each AI call in memory, and in Postgres when `DATABASE_URL` is set; serves `GET /usage` | `app/fixer/llm.py`, Postgres |
| `app/fixer/wcag.py` | Maps axe tags (`wcag143`) to dotted WCAG criteria (`1.4.3`) | Called by `app.fixer.fixer` |
| `app/static/index.html` | The web UI: form, progress, results, filters, export, themes | The API over `fetch` |
| `run_batch_scan.py` | Batch helper: posts a list of sites to the running API and saves the reports | The API |

### Flow 1 — Scan, fix, verify (synchronous, 240 s budget)

1. `app/main.py` validates the URL with Pydantic (scheme, host, length).
2. `app/security.py` resolves the host and raises `SSRFBlocked` if any address is non-public; `app/main.py` answers `422`.
3. `app/main.py` takes a slot from the bounded semaphore; if none is free it answers `429` with `Retry-After: 30`.
4. `app/fixer/fixer.py` launches headless Chromium and installs the request guard, which checks every request the page makes against the same address rule.
5. The page is loaded with a `networkidle` wait and the `PAGE_LOAD_TIMEOUT_S` timeout; failure raises `ScanTimeout` → `504`, or `SSRFBlocked` → `422` if the page itself navigated or redirected to an internal address.
6. axe-core runs on the whole page. The violating nodes are flattened into `(violation, node)` pairs and sorted by severity, then by numeric WCAG criterion.
7. For each of the first 20 pairs, within the time budget: the strategy is looked up. A manual rule, an iframe/shadow-DOM target, or a document-level target stops at `manual_review`.
8. The rules currently firing on that element are recorded, then the fix is computed (deterministically or through the LLM) and applied to the live DOM, with the previous state captured for undo.
9. axe-core is re-run scoped to that single element. The fix is `verified` only if the original rule and no new rule fire on it; otherwise the fix is reverted and reported `not_verified` with the reason.
10. An exception on one element is caught, the DOM is reverted, and that element is reported with status `error`; an `LLMUnavailable` is re-raised and ends the scan with `502`.
11. The report is serialized by `app/main.py` and the semaphore slot is released.

Failure note: a failed verification rescan is reported as `not_verified` with `detail` "could not re-run the audit to verify the fix", never as `verified`.

### Flow 2 — LLM fix generation (synchronous, 60 s per call)

1. `app/fixer/generator.py` builds the prompt from the rule help, WCAG criterion, failure summary, the element's HTML, and the surrounding context.
2. `app/fixer/llm.py` reads the configuration from the environment, posts to `<base_url>/chat/completions`, and on `429`, transient 5xx or a timeout moves to the next configured model; with none ready it retries up to 3 times, honoring `Retry-After` up to 10 s.
3. The response is parsed as JSON against the requested schema.
4. The output is validated: HTML safety for element mode, value cleanup for attribute mode, the `decorative` sentinel mapped to `alt=""`.
5. Unless `SANITY_CHECK=0`, a second call asks whether the fix plausibly resolves the issue; the answer becomes `llm_validated`.
6. A rejected or unusable output downgrades that element to `fix_generation_failed`; an unavailable provider aborts the scan.

### Key design decisions

- **Verify by re-auditing the element instead of comparing axe's `target` strings:** axe may describe the same element as `#email` on one run and `form > input#email` on the next, so matching target strings could miss a still-broken element and wrongly report `verified`. The rescan is scoped to the selector, and a rescan that cannot be completed is treated as "still broken".
- **Deterministic fixes instead of an LLM call for colour contrast and page language:** both are pure computations with a provable answer, so the model is not asked and the result does not depend on the provider.
- **One synchronous request per scan instead of a job queue with streaming:** v1 has no persistence and no multi-user story, so the queue would add moving parts without a user-facing gain; the time budget and the 20-element cap bound the request instead.
- **A blocking semaphore with a `429` instead of queueing:** extra scans are refused immediately and the client is told when to come back, which keeps the browser's memory bounded.
- **Blocking non-public addresses by DNS resolution instead of an IP allowlist:** the target can be any public site, so the rule has to be "must be globally routable" rather than "must be on a list".
- **Checking every in-page request, not just the entry URL:** a public page can redirect or fetch an internal address, and that would otherwise be a working SSRF path.
- **Rejecting the LLM's HTML by parsing it instead of trusting a string filter:** a real HTML parser sees nested and malformed markup that a regex would let through.
- **Reverting any fix that fails verification instead of keeping it:** a passing fix that introduced a different violation is worse than no fix, so the DOM is restored and the problem is reported.
- **Treating an unverifiable fix as `not_verified` instead of `unknown` or `verified`:** the report only has pass/fail semantics, and claiming success without proof is the failure mode this whole design exists to prevent.

## Project structure

One repo, two entry points: the API and UI (`app/main.py`, started with `uvicorn app.main:app`) and the batch helper (`run_batch_scan.py`, which talks to a running API).

```text
app/
├── main.py               # FastAPI app: GET /, GET /health, POST /scan, error mapping
├── usage.py             # AI call counts for the "AI models" part of the page
├── security.py           # SSRF guard: DNS resolve + public-address check
├── static/index.html     # Web UI (single file: form, progress, results, filters, themes)
└── fixer/
    ├── fixer.py          # The pipeline: load, scan, fix, verify, revert, report
    ├── rules.py          # Registry: strategy per axe rule, deterministic fixers, prompt hints
    ├── generator.py      # Builds LLM prompts, calls the model, validates the output
    ├── llm.py            # OpenAI-compatible chat client: config, retries, JSON, images
    └── wcag.py           # Maps axe tags (wcag143) to dotted criteria (1.4.3)
tests/                    # pytest suite: API, SSRF guard, rules/WCAG, LLM parsing, fixer helpers
test_pages/               # Local HTML fixtures used during development
results/                  # Folder for reports written by run_batch_scan.py (git-ignored)
run_batch_scan.py         # Helper that scans a list of sites and saves JSON reports
Dockerfile                # python:3.12-slim image with Chromium and libatomic1, non-root
docker-compose.yml        # Resource limits, healthcheck, 127.0.0.1-only port publish
requirements.txt          # Runtime dependencies
requirements-dev.txt      # Adds pytest, httpx, ruff
.env.example              # Configuration template
```

Layering rule: **HTTP layer (`app/main.py`) → pipeline (`app/fixer/fixer.py`) → strategy modules (`rules.py`, `generator.py`, `llm.py`) → browser and provider**. `app/main.py` knows about the report shape but not about axe; `app/fixer/fixer.py` knows about axe but not about HTTP; `llm.py` knows about the provider but not about accessibility. Only `app/main.py` imports FastAPI; only `llm.py` imports `requests`.

## Build order plan

Inferred from the codebase; this is not the actual build history.

6 phases, about 3 weeks part-time (inferred). Each phase ends with something that runs. Do not start a phase until the previous one's done check passes.

### Phase 0 — Foundation (2 days)

- [ ] Scaffold the FastAPI app with `GET /health` and the static web UI.
- [ ] Add the SSRF guard and the URL validation.
- [ ] Add the pytest and ruff setup.

Done when: `docker compose up --build` starts the service, `/health` returns `200 {"status": "ok"}`, and `pytest` and `ruff check .` both pass.

### Phase 1 — Audit pipeline (3 days)

- [ ] Load the page in headless Chromium with a request guard on every request.
- [ ] Run axe-core and flatten the violations into `(violation, node)` pairs.
- [ ] Sort by severity and WCAG criterion, and cap the number processed.

Done when: `fix_page` on a fixture page returns `total_violations_found` equal to the number of axe violating nodes.

### Phase 2 — Deterministic fixes and verification (3 days)

- [ ] Implement the colour-contrast fixer and the page-language fixer.
- [ ] Implement apply-then-verify with the element-scoped rescan and the revert path.
- [ ] Add the `not_verified` / `manual_review` / `not_applicable` statuses.

Done when: a fixture page's contrast and language violations come back as `verified` and a deliberately broken fix comes back as `not_verified` with the DOM restored.

### Phase 3 — LLM integration (4 days)

- [ ] Implement the OpenAI-compatible client with config lookup, retries, and backoff.
- [ ] Implement the prompt builders and the attribute and element modes.
- [ ] Implement the output validation: HTML safety, attribute cleanup, identity guards.
- [ ] Implement the self-check call.

Done when: `generate_attribute_fix` and `generate_fix` produce a cleaned fix from a mocked provider response, and unsafe HTML is rejected.

### Phase 4 — API, UI, and report (3 days)

- [ ] Implement `POST /scan` with the concurrency limit and the error mapping.
- [ ] Build the results view with status and severity filters, copy, and JSON export.
- [ ] Write the batch helper.

Done when: `POST /scan` against a public URL returns a report, and every documented error code (`422`, `429`, `502`, `504`) is reachable.

### Phase 5 — Hardening and packaging (2 days)

- [ ] Add the Docker image with Chromium and a non-root user.
- [ ] Add the healthcheck, resource limits, and the `127.0.0.1`-only port publish.
- [ ] Write the README.

Done when: `docker compose up --build` produces a healthy container that serves the UI and completes a real scan.

### Phase 6 — Verification pass (2 days)

- [ ] Audit the whole codebase for defects, fix them, and add regression tests.
- [ ] Reconcile the README with the code.
- [ ] Write `PROJECT_DOCUMENTATION.md`.

Done when: `pytest` reports 51 passing tests, `ruff check .` reports no findings, and no defect found during the pass is left unfixed or undocumented.

## Open questions

| # | Question | Why it matters |
| --- | --- | --- |
| 1 | Should the service be exposed beyond `127.0.0.1`? | It has no authentication and no per-user rate limiting, so exposing it as-is would let anyone use the browser and the LLM budget. |
| 2 | Which LLM provider and model should be the shipped default? | The code defaults to Groq `openai/gpt-oss-20b`; the quality of the generated fixes depends on it and no live accuracy measurement exists yet. |
| 3 | Should the 20-element cap be raised or made configurable? | It is a hard constant in `app/fixer/fixer.py`; pages with more violations are only partially fixed. |
| 4 | Should a failed verification rescan be reported as a distinct status rather than `not_verified`? | Today "could not check" and "checked and failed" share a status, and only the `detail` field distinguishes them. |
| 5 | Should the vision path be enabled? | `SUPPORTS_IMAGES = False` keeps alt text context-based; enabling it needs a multimodal provider and a cost decision. |
| 6 | Is a job queue with progress streaming needed before real users? | The current design holds one HTTP request open for the whole scan, which a reverse proxy with a short timeout will cut off. |
| 7 | Should the project live in a public repository as-is? | The `.env` template and the batch helper expose the default provider and a sample site list; `handoff.md`, `taskleft.md` and `task-completed.md` are working files that would need a decision before publishing. |
