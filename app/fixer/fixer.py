import base64
import contextlib
import io
import itertools
import logging
import os
import re
import time
from collections.abc import Callable
from pathlib import Path
from urllib.parse import urldefrag, urlparse

from axe_playwright_python.sync_playwright import Axe
from PIL import Image
from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import Page, Route, sync_playwright
from playwright.sync_api import TimeoutError as PlaywrightTimeoutError

from app.fixer.generator import generate_attribute_fix, generate_fix
from app.fixer.llm import SUPPORTS_IMAGES, LLMUnavailable
from app.fixer.memory import MemoryGuard
from app.fixer.rules import get_rule
from app.fixer.wcag import extract_wcag_criterion
from app.security import SSRFBlocked, assert_public_host

logger = logging.getLogger("accesspilot")

# The free host has 512 MB. A smaller JavaScript heap and fewer renderer
# processes let one scan fit (measured: a 22,000-element page needed 750 MB).
CHROMIUM_ARGS = [
    "--js-flags=--max-old-space-size=160 --max-semi-space-size=2",
    "--renderer-process-limit=1",
    "--disable-site-isolation-trials",
]
if os.environ.get("CHROMIUM_NO_SANDBOX") == "1":
    CHROMIUM_ARGS.append("--no-sandbox")

PAGE_LOAD_TIMEOUT_S = int(os.environ.get("PAGE_LOAD_TIMEOUT_S", "120"))
PAGE_LOAD_TIMEOUT_MS = PAGE_LOAD_TIMEOUT_S * 1000
NODE_TIMEOUT_MS = 10_000
SCAN_TIME_BUDGET_S = int(os.environ.get("SCAN_TIME_BUDGET_S", "240"))
MAX_VIOLATIONS_PROCESSED = 20
# The audit's memory grows with the page, so a bigger page is checked only up
# to this many elements. 0 means no limit.
MAX_PAGE_ELEMENTS = int(os.environ.get("MAX_PAGE_ELEMENTS", "5000"))
# How long to wait, after the page has loaded, for its network to go quiet.
SETTLE_TIMEOUT_MS = 30_000
# After this many issues in a row that no AI model would answer, the scan stops
# asking, so that used-up limits do not hold the server for a long time.
MAX_UNANSWERED_ISSUES = 3
AUDIT_ATTEMPTS = 3
AI_SKIPPED_MESSAGE = (
    f"Not sent to the AI: no model answered {MAX_UNANSWERED_ISSUES} issues in a "
    "row, so the usage limit is taken to be used up. Try again later."
)


class ScanTimeout(Exception):
    pass


class PageTooHeavy(Exception):
    pass


TOO_HEAVY_MESSAGE = (
    "This page is too heavy to check on this server: it needs more memory than "
    "the server has."
)


# Sentinel rule id used when the verification rescan could not be completed.
# A fix is never reported as verified without a working rescan.
RESCAN_FAILED = "__rescan_failed__"


def rescan_and_check(page: Page, selector: str) -> list[str]:
    """Return the ids of the rules that still fire on the element at `selector`.

    The audit is scoped to the element instead of matching axe's `target`
    strings. Axe is free to describe the same element differently between two
    runs (a CSS path instead of an id, a nested list for shadow DOM), so
    comparing target strings can miss a still-broken element and wrongly mark
    a fix as verified.
    """
    try:
        violations = Axe().run(page, selector).response["violations"]
    except (PlaywrightError, KeyError, TypeError):
        logger.exception("Rescan failed for %s", selector)
        # Treat an unusable rescan as "still broken" so a fix is never
        # reported as verified without proof.
        return [RESCAN_FAILED]

    return [violation["id"] for violation in violations]


_REPLACE_JS = """
(el, html) => {
  const tpl = document.createElement('template');
  tpl.innerHTML = html.trim();
  if (tpl.content.children.length !== 1) {
    return { ok: false, reason: 'fix must be exactly one HTML element' };
  }
  const fresh = tpl.content.firstElementChild;
  const mark = el.getAttribute('data-accesspilot');
  if (mark !== null) fresh.setAttribute('data-accesspilot', mark);
  el.replaceWith(fresh);
  window.__ap_undo = () => fresh.replaceWith(el);
  return { ok: true };
}
"""

_ATTR_JS = """
(el, [name, value]) => {
  const prev = el.getAttribute(name);
  el.setAttribute(name, value);
  window.__ap_undo = () => {
    if (prev === null) el.removeAttribute(name);
    else el.setAttribute(name, prev);
  };
  return { ok: true };
}
"""

_REVERT_JS = """
() => {
  if (window.__ap_undo) {
    window.__ap_undo();
    window.__ap_undo = null;
  }
}
"""

_DOCUMENT_LEVEL = {"html", "body"}
_MARK_JS = "(el, mark) => el.setAttribute('data-accesspilot', mark)"
_marks = itertools.count(1)

# Removes everything after the first `limit` elements. Returns the page's full
# element count when something was removed.
_TRIM_JS = """
(limit) => {
  const total = document.getElementsByTagName('*').length;
  if (total <= limit || !document.body) return null;
  const inBody = [...document.body.getElementsByTagName('*')];
  const keep = Math.max(0, limit - (total - inBody.length));
  for (let i = inBody.length - 1; i >= keep; i--) inBody[i].remove();
  return total;
}
"""


_SURROUNDING_JS = r"""
(el) => {
  const clean = (t) => (t || '').replace(/\s+/g, ' ').trim().slice(0, 80);
  const p = el.parentElement;
  if (!p) return null;
  const cls = typeof p.className === 'string' && p.className.trim()
    ? '.' + p.className.trim().split(/\s+/).join('.') : '';
  const before = el.previousElementSibling ? clean(el.previousElementSibling.textContent) : '';
  const after = el.nextElementSibling ? clean(el.nextElementSibling.textContent) : '';
  let inside = '';
  if (!before && !after && !['MAIN', 'BODY', 'HTML'].includes(p.tagName)) {
    inside = clean(p.textContent);
  }
  return { parent: p.tagName.toLowerCase() + cls, before, after, inside };
}
"""


def surrounding_context(page: Page, selector: str) -> str | None:
    info = page.locator(selector).evaluate(_SURROUNDING_JS)
    if not info:
        return None
    parts = [f"inside <{info['parent']}>"]
    if info["before"]:
        parts.append(f'text before it: "{info["before"]}"')
    if info["after"]:
        parts.append(f'text after it: "{info["after"]}"')
    if info["inside"]:
        parts.append(f'text in its container: "{info["inside"]}"')
    return "; ".join(parts)


def element_screenshot(page: Page, selector: str) -> bytes | None:
    try:
        return page.locator(selector).screenshot(type="png", timeout=5000)
    except PlaywrightError:
        logger.warning("Could not screenshot %s", selector, exc_info=True)
        return None


def is_blank_image(png: bytes) -> bool:
    try:
        colors = Image.open(io.BytesIO(png)).convert("RGB").getcolors(maxcolors=16)
    except (OSError, ValueError):
        logger.warning("Could not read the image bytes", exc_info=True)
        return False
    return colors is not None and len(colors) == 1


def _is_shown(page: Page, selector: str) -> bool:
    """False for an <img> whose picture never arrived: there is nothing to see."""
    return page.locator(selector).evaluate(
        "(el) => el.tagName !== 'IMG' || (el.complete && el.naturalWidth > 0)"
    )


def build_violation_context(
    violation: dict, node: dict, surrounding: str | None = None
) -> dict:
    return {
        "issue_type": violation["id"],
        "rule_help": violation.get("help"),
        "wcag_criterion": extract_wcag_criterion(violation.get("tags", [])),
        "failure_summary": node.get("failureSummary") or violation["help"],
        "original_html": node["html"],
        "surrounding": surrounding,
    }


def apply_generated_fix(page: Page, selector: str, fix_code: str) -> tuple[bool, str]:
    result = page.locator(selector).evaluate(_REPLACE_JS, fix_code)
    return result["ok"], result.get("reason", "")


def revert_fix(page: Page) -> None:
    page.evaluate(_REVERT_JS)


def _normalize(html: str) -> str:
    return " ".join(html.split())


def _selector_of(node: dict) -> str:
    target = node["target"]
    return " >> ".join(str(t) for t in target)


def _is_simple_target(node: dict) -> bool:
    target = node["target"]
    return len(target) == 1 and isinstance(target[0], str)


def _new_result(violation: dict, node: dict, strategy: str) -> dict:
    return {
        "rule_id": violation["id"],
        "wcag_criterion": extract_wcag_criterion(violation.get("tags", [])),
        "severity": violation.get("impact"),
        "strategy": strategy,
        "selector": _selector_of(node),
        "original_html": node["html"],
        "fix_code": None,
        "explanation": None,
        "llm_validated": False,
        "rescan_validated": False,
        "needs_review": False,
        "status": None,
        "detail": "",
        "model": None,  # (host, model) that wrote the fix, when one did
    }


def _decide(page: Page, selector: str, rule_id: str, rules_before: set, result: dict) -> dict:
    rules_after = set(rescan_and_check(page, selector))
    introduced = sorted(rules_after - rules_before - {RESCAN_FAILED})
    passed = (
        RESCAN_FAILED not in rules_after
        and rule_id not in rules_after
        and not introduced
    )
    result["rescan_validated"] = passed

    if passed:
        result["status"] = "verified"
        return result

    revert_fix(page)
    result["status"] = "not_verified"
    notes = []
    if RESCAN_FAILED in rules_after:
        notes.append("could not re-run the audit to verify the fix")
    if rule_id in rules_after:
        notes.append(f"'{rule_id}' still fires on the element")
    if introduced:
        notes.append(f"fix introduced: {introduced}")
    result["detail"] = "; ".join(notes)
    return result


def _not_asked(result: dict) -> dict:
    result.update(status="fix_generation_failed", detail=AI_SKIPPED_MESSAGE)
    return result


def _mark(page: Page, selector: str) -> str:
    """Tag the element and return a selector that survives the fix.

    Axe may find it by the very attribute a fix changes, such as
    button[aria-label="..."].
    """
    mark = str(next(_marks))
    page.locator(selector).evaluate(_MARK_JS, mark)
    return f'[data-accesspilot="{mark}"]'


def fix_and_verify_node(
    page: Page, violation: dict, node: dict, ask_ai: bool = True
) -> dict:
    rule_id = violation["id"]
    rule = get_rule(rule_id)
    strategy = rule["strategy"]
    result = _new_result(violation, node, strategy)

    if strategy != "manual" and not _is_simple_target(node):
        result["strategy"] = "manual"
        result["status"] = "manual_review"
        result["detail"] = (
            "element is inside an iframe or shadow DOM; not attempted "
            f"({violation['help']}; {violation.get('helpUrl', '')})"
        )
        return result

    if strategy == "manual":
        result["status"] = "manual_review"
        result["detail"] = f"{violation['help']} ({violation.get('helpUrl', '')})"
        return result

    target = node["target"][0]
    selector = _mark(page, target)
    rules_before = set(rescan_and_check(page, selector))

    if strategy == "deterministic":
        fix = rule["fix"](violation, node)
        if fix is None:
            result["status"] = "manual_review"
            result["detail"] = (
                "couldn't compute a safe automatic fix "
                f"({violation['help']}; {violation.get('helpUrl', '')})"
            )
            return result

        result.update(
            fix_code=fix.fix_code,
            explanation=fix.explanation,
            needs_review=fix.needs_review,
        )
        outcome = page.locator(selector).evaluate(fix.js, fix.arg)
        if not outcome.get("ok"):
            result.update(status="not_applicable", detail=outcome.get("reason", ""))
            return result
        if outcome.get("fix_code"):  # a fix worked out from the page itself
            result["fix_code"] = outcome["fix_code"]
        return _decide(page, selector, rule_id, rules_before, result)

    if target in _DOCUMENT_LEVEL:
        result["strategy"] = "manual"
        result["status"] = "manual_review"
        result["detail"] = (
            "violation is on the whole document; not attempted by the model "
            f"({violation['help']}; {violation.get('helpUrl', '')})"
        )
        return result

    context = build_violation_context(
        violation, node, surrounding=surrounding_context(page, selector)
    )

    if rule.get("mode") == "attribute":
        attribute = rule["attribute"]
        image_b64 = None
        if rule.get("vision") and _is_shown(page, selector):
            png = element_screenshot(page, selector)
            if png is not None:
                if attribute == "alt" and is_blank_image(png):
                    result.update(
                        fix_code='alt=""',
                        explanation=(
                            "The image has no visible content (a single uniform "
                            "color), so it was marked decorative with empty alt text."
                        ),
                        needs_review=bool(rule.get("needs_review")),
                    )
                    page.locator(selector).evaluate(_ATTR_JS, [attribute, ""])
                    return _decide(page, selector, rule_id, rules_before, result)
                if SUPPORTS_IMAGES:
                    image_b64 = base64.b64encode(png).decode("ascii")

        if not ask_ai:
            return _not_asked(result)
        fix = generate_attribute_fix(context, attribute, image_b64=image_b64)
        if fix.fix_generation_failed:
            result.update(status="fix_generation_failed", detail=fix.failure_reason)
            return result

        result.update(
            fix_code=fix.fix_code,
            explanation=fix.explanation,
            llm_validated=fix.llm_validated,
            needs_review=bool(rule.get("needs_review")),
            model=fix.model,
        )
        page.locator(selector).evaluate(_ATTR_JS, [attribute, fix.attribute_value])
        return _decide(page, selector, rule_id, rules_before, result)

    if not ask_ai:
        return _not_asked(result)
    fix = generate_fix(context)
    if fix.fix_generation_failed:
        result.update(status="fix_generation_failed", detail=fix.failure_reason)
        return result

    result.update(
        fix_code=fix.fix_code,
        explanation=fix.explanation,
        llm_validated=fix.llm_validated,
        model=fix.model,
    )

    original_tag = page.locator(selector).evaluate("(el) => el.tagName")
    original_inner = _normalize(page.locator(selector).evaluate("(el) => el.innerHTML"))
    ok, reason = apply_generated_fix(page, selector, fix.fix_code)
    if not ok:
        result.update(status="not_applicable", detail=reason)
        return result

    matches = page.locator(selector).count()
    new_tag = None
    new_inner = None
    if matches:
        new_tag = page.locator(selector).first.evaluate("(el) => el.tagName")
        new_inner = _normalize(page.locator(selector).first.evaluate("(el) => el.innerHTML"))
    if matches != 1 or new_tag != original_tag:
        revert_fix(page)
        result.update(
            status="not_applicable",
            detail=(
                f"element identity changed (selector matches {matches}, "
                f"tag {original_tag} -> {new_tag})"
            ),
        )
        return result

    if new_inner != original_inner:
        revert_fix(page)
        result.update(
            status="not_applicable",
            detail="fix changed the element's inner content; not applied",
        )
        return result

    return _decide(page, selector, rule_id, rules_before, result)


def resolve_target(target: str) -> str:
    if target.startswith(("http://", "https://")):
        return target
    return Path(target).resolve().as_uri()


_SEVERITY_ORDER = {"critical": 0, "serious": 1, "moderate": 2, "minor": 3}


def _sort_key(pair: tuple[dict, dict]) -> tuple[int, tuple[int, ...]]:
    violation, _node = pair
    severity_rank = _SEVERITY_ORDER.get(violation.get("impact"), 4)
    wcag = extract_wcag_criterion(violation.get("tags", [])) or "9.9.9"
    return (severity_rank, tuple(int(part) for part in wcag.split(".")))


def _install_request_guard(
    page: Page,
    blocked: list[str],
    tight: Callable[[], bool] = lambda: False,
    left_out: list[str] | None = None,
) -> None:
    """Abort every request to a non-public address, including redirect hops.

    `page.route` only sees the first URL of a redirect chain, so a public page
    could redirect the browser to an internal one. A DevTools session pauses
    each hop as well. `blocked` collects blocked page navigations only. While
    `tight()` only the page and its style sheets are loaded; `left_out` collects
    the kind of everything else.
    """
    host_ok: dict[str, bool] = {}

    def allowed(url: str) -> bool:
        parsed = urlparse(url)
        if parsed.scheme in ("data", "blob", "about"):
            return True
        host = parsed.hostname or ""
        if host not in host_ok:
            try:
                assert_public_host(url)
                host_ok[host] = True
            except (SSRFBlocked, UnicodeError, OSError, ValueError):
                # Any failure (SSRFBlocked, UnicodeError, a DNS error, ...)
                # blocks the request; never let an exception escape a handler.
                host_ok[host] = False
        return host_ok[host]

    def handle(route: Route) -> None:
        request = route.request
        if allowed(request.url):
            # The audit never looks inside frames (mostly adverts) or plays
            # media, and both cost a lot of memory, so neither is loaded.
            if request.is_navigation_request() and request.frame.parent_frame is not None:
                route.fulfill(body="", content_type="text/html")
            elif request.resource_type == "media":
                route.abort("blockedbyclient")
            elif request.resource_type not in ("document", "stylesheet") and tight():
                if left_out is not None:
                    left_out.append(request.resource_type)
                route.abort("blockedbyclient")
            else:
                route.continue_()
            return
        # Only a blocked page navigation explains a failed load. A blocked
        # image or script must not turn a slow page into an SSRF error.
        if request.is_navigation_request() and request.frame.parent_frame is None:
            blocked.append(request.url)
        route.abort("blockedbyclient")

    page.route("**/*", handle)

    session = page.context.new_cdp_session(page)
    main_frame = session.send("Page.getFrameTree")["frameTree"]["frame"]["id"]

    def on_paused(event: dict) -> None:
        url = event["request"]["url"]
        request_id = {"requestId": event["requestId"]}
        try:
            if allowed(url):
                session.send("Fetch.continueRequest", request_id)
                return
            if event.get("resourceType") == "Document" and event.get("frameId") == main_frame:
                blocked.append(url)
            session.send(
                "Fetch.failRequest", {**request_id, "errorReason": "BlockedByClient"}
            )
        except PlaywrightError:
            # The request is already gone, for example the page is closing.
            logger.debug("Could not resolve a paused request", exc_info=True)

    session.on("Fetch.requestPaused", on_paused)
    session.send("Fetch.enable", {"patterns": [{"urlPattern": "*"}]})


def _error_result(violation: dict, node: dict) -> dict:
    result = _new_result(violation, node, get_rule(violation["id"])["strategy"])
    result["status"] = "error"
    result["detail"] = "this element could not be processed automatically"
    return result


def _collect_garbage(page: Page) -> None:
    session = page.context.new_cdp_session(page)
    session.send("HeapProfiler.collectGarbage")
    session.detach()


# The page as it stands, without what would change it again. Rules that scripts
# added to a style sheet are not in its text, so they are written out.
_STATIC_COPY_JS = """
() => {
  const copy = document.documentElement.cloneNode(true);
  const written = copy.querySelectorAll('style');
  document.querySelectorAll('style').forEach((style, i) => {
    if (style.textContent.trim() || !style.sheet || !written[i]) return;
    written[i].textContent =
      [...style.sheet.cssRules].map((rule) => rule.cssText).join('\\n');
  });
  copy.querySelectorAll('script, meta[http-equiv="refresh" i]')
    .forEach((node) => node.remove());
  return '<!DOCTYPE html>' + copy.outerHTML;
}
"""


# what in an HTML text would change the page again once it is shown
_CHANGES_PAGE_RE = re.compile(
    r"<script\b[^>]*>.*?</script\s*>|<meta\b[^>]*http-equiv\s*=\s*[\"']?refresh[^>]*>",
    re.IGNORECASE | re.DOTALL,
)


def _tag_count(html: str) -> int:
    return len(re.findall(r"<[a-zA-Z]", html))


def _freeze(page: Page, sent: str = "") -> bool:
    """Put a copy of the page without its scripts in its place, at the same address.

    `sent` is what the server answered with. It is shown instead of the copy
    when the scripts have emptied the page, as yahoo.com does at times when
    some of them are left out. False when the page could not be copied; it is
    then audited as it is.
    """
    try:
        address = urldefrag(page.url).url
        html = page.evaluate(_STATIC_COPY_JS)
    except PlaywrightError:
        logger.warning("Could not copy a heavy page", exc_info=True)
        return False
    sent = _CHANGES_PAGE_RE.sub("", sent)
    if _tag_count(html) * 2 < _tag_count(sent):
        logger.warning("Scripts emptied the page; auditing it as the server sent it")
        html = sent
    page.route(
        lambda url: url == address,
        lambda route: route.fulfill(body=html, content_type="text/html; charset=utf-8"),
        times=1,
    )
    # From here the original is gone, so a failure must end the scan: auditing
    # the blank page would report problems the site does not have.
    page.goto("about:blank")
    _collect_garbage(page)
    page.goto(address, wait_until="load", timeout=PAGE_LOAD_TIMEOUT_MS)
    return True


def _trim(page: Page) -> int | None:
    """Cut an oversized page down. Returns its element count if it was cut."""
    if not MAX_PAGE_ELEMENTS:
        return None
    page_elements = page.evaluate(_TRIM_JS, MAX_PAGE_ELEMENTS)
    if page_elements:  # free the removed elements before going on
        _collect_garbage(page)
    return page_elements


def _freeze_if_tight(
    page: Page, guard: MemoryGuard, sent: str
) -> tuple[bool, int | None]:
    """Copy a page that is short of memory, trimmed first so the copy is small."""
    if not guard.tight():
        return False, None
    trimmed = None
    # a heavy page can reload itself at any point of this, so try again then
    for _ in range(AUDIT_ATTEMPTS):
        try:
            with contextlib.suppress(PlaywrightTimeoutError):
                page.wait_for_load_state("load", timeout=SETTLE_TIMEOUT_MS)
            trimmed = _trim(page)
        except PlaywrightError:
            logger.warning("Could not trim a heavy page", exc_info=True)
            continue
        # a trimmed page is meant to be smaller than what was sent
        if _freeze(page, "" if trimmed else sent):
            return True, trimmed
    return False, trimmed


def _audit(page: Page) -> tuple[list[dict], int | None]:
    """Trim an oversized page and run axe on it.

    Some pages (yahoo.com) reload themselves now and then. The audit breaks
    when that happens under it, so the reloaded page is audited instead.
    Returns the violations and, for a trimmed page, its element count.
    """
    for attempt in range(1, AUDIT_ATTEMPTS + 1):
        try:
            page_elements = _trim(page)
            return Axe().run(page).response["violations"], page_elements
        except PlaywrightError as e:
            if "context was destroyed" not in str(e) or attempt == AUDIT_ATTEMPTS:
                raise
            logger.warning("The page reloaded during the audit; auditing it again")
            with contextlib.suppress(PlaywrightTimeoutError):
                page.wait_for_load_state("networkidle", timeout=SETTLE_TIMEOUT_MS)


def fix_page(fixture_path: str, wait_turn: Callable[[], bool] | None = None) -> dict:
    url = resolve_target(fixture_path)
    results = []
    blocked: list[str] = []
    left_out: list[str] = []  # not downloaded, to save memory
    frozen = False
    started = time.monotonic()
    paused = 0.0

    with sync_playwright() as p, MemoryGuard() as guard:
        browser = p.chromium.launch(headless=True, args=CHROMIUM_ARGS)
        try:
            page = browser.new_page(service_workers="block")
            if url.startswith(("http://", "https://")):
                _install_request_guard(page, blocked, guard.tight, left_out)
            try:
                response = page.goto(
                    url, wait_until="load", timeout=PAGE_LOAD_TIMEOUT_MS
                )
            except Exception as e:
                if guard.tripped:
                    raise PageTooHeavy(TOO_HEAVY_MESSAGE) from e
                if blocked:
                    raise SSRFBlocked(
                        "The page redirected to, or required, a non-public "
                        "address; internal and private targets can't be scanned."
                    ) from e
                logger.warning("Could not load %s: %s", url, e)
                raise ScanTimeout(
                    "The page failed to load or didn't finish loading "
                    f"within {PAGE_LOAD_TIMEOUT_S}s."
                ) from e

            # A heavy page is copied before its scripts can use up the memory or
            # tear it down; only one that is still light is given time to settle.
            sent = ""
            if response:  # gone already if the page has moved on
                with contextlib.suppress(PlaywrightError):
                    sent = response.text()
            frozen, trimmed = _freeze_if_tight(page, guard, sent)
            if not frozen:
                # Pages with adverts or live feeds never go quiet; audit them anyway.
                with contextlib.suppress(PlaywrightTimeoutError):
                    page.wait_for_load_state("networkidle", timeout=SETTLE_TIMEOUT_MS)
                frozen, trimmed = _freeze_if_tight(page, guard, sent)

            page.set_default_timeout(NODE_TIMEOUT_MS)
            violations, page_elements = _audit(page)
            page_elements = trimmed or page_elements

            all_pairs = [
                (violation, node)
                for violation in violations
                for node in violation["nodes"]
            ]
            all_pairs.sort(key=_sort_key)

            total_found = len(all_pairs)
            unanswered = 0  # issues in a row that no AI model would answer
            for violation, node in all_pairs[:MAX_VIOLATIONS_PROCESSED]:
                if wait_turn is not None:  # holds here while the scan is paused
                    asked = time.monotonic()
                    if not wait_turn():
                        break
                    paused += time.monotonic() - asked
                if guard.tripped:
                    break
                if time.monotonic() - started - paused > SCAN_TIME_BUDGET_S:
                    logger.warning("Scan time budget reached for %s", url)
                    break
                try:
                    asking = unanswered < MAX_UNANSWERED_ISSUES
                    result = fix_and_verify_node(page, violation, node, ask_ai=asking)
                    if asking and result["status"] == "fix_generation_failed":
                        # a reason is given only when no model would answer
                        unanswered = unanswered + 1 if result["detail"] else 0
                    elif asking and result["model"]:
                        unanswered = 0
                except LLMUnavailable:
                    raise
                except Exception:
                    # One unprocessable element must not abort the whole scan.
                    logger.exception("Failed processing %s", _selector_of(node))
                    try:
                        revert_fix(page)
                    except PlaywrightError:
                        logger.warning("Could not revert the last fix", exc_info=True)
                    result = _error_result(violation, node)
                if guard.tripped:  # the page is gone: this issue was not finished
                    break
                results.append(result)
                if guard.tight():  # each check leaves garbage behind
                    _collect_garbage(page)
        except PlaywrightError as e:
            if guard.tripped:
                raise PageTooHeavy(TOO_HEAVY_MESSAGE) from e
            raise
        finally:
            browser.close()

    return {
        "total_violations_found": total_found,
        "violations_processed": len(results),
        "results": results,
        # set only when the page was too big to check in full
        "page_elements": page_elements,
        "checked_elements": MAX_PAGE_ELEMENTS if page_elements else None,
        "stopped_for_memory": guard.tripped,
        "limited_load": frozen or bool(left_out),
    }
