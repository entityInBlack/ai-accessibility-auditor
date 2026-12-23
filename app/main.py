import asyncio
import logging
import os
import threading
from pathlib import Path
from typing import Literal
from urllib.parse import urlparse

from fastapi import FastAPI, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field, field_validator

from app import usage
from app.fixer import llm
from app.fixer.fixer import PageTooHeavy, ScanTimeout, fix_page
from app.fixer.llm import LLMUnavailable
from app.security import SSRFBlocked, assert_public_host

logger = logging.getLogger("accesspilot")
llm.on_call = usage.record

app = FastAPI(
    title="AccessPilot",
    description="AI-powered web accessibility auditor -- scan, fix, verify.",
    version="1.0.0",
)

STATIC_DIR = Path(__file__).parent / "static"
MAX_URL_LENGTH = 2048

MAX_CONCURRENT_SCANS = int(os.environ.get("MAX_CONCURRENT_SCANS", "1"))
_scan_slots = threading.BoundedSemaphore(MAX_CONCURRENT_SCANS)
# A paused scan keeps its browser and its slot, so it is not held for ever.
MAX_PAUSE_S = 600
# how often a running scan checks that its visitor is still connected
DISCONNECT_CHECK_S = 2.0


class ScanControl:
    """Lets the page pause, resume or stop the scan it started."""

    def __init__(self) -> None:
        self.go = threading.Event()
        self.go.set()
        self.stopped = False

    def stop(self) -> None:
        self.stopped = True
        self.go.set()

    def wait_turn(self) -> bool:
        """Block while paused. False means: process nothing more."""
        if not self.go.wait(MAX_PAUSE_S):
            self.stopped = True
        return not self.stopped


_controls: dict[str, ScanControl] = {}  # scan id -> the running scan


class ScanRequest(BaseModel):
    url: str
    # a random id from the page; with it the page can pause or stop this scan
    scan_id: str | None = Field(None, pattern=r"^[A-Za-z0-9-]{16,64}$")

    @field_validator("url")
    @classmethod
    def must_be_http_url(cls, value: str) -> str:
        parsed = urlparse(value)
        if (
            parsed.scheme not in ("http", "https")
            or not parsed.netloc
            or len(value) > MAX_URL_LENGTH
        ):
            raise ValueError(
                "url must be a well-formed http:// or https:// URL "
                f"(max {MAX_URL_LENGTH} characters)"
            )
        return value


def _violation_json(result: dict) -> dict:
    return {
        "issue_type": result["rule_id"],
        "wcag_criterion": result["wcag_criterion"],
        "selector": result["selector"],
        "severity": result["severity"],
        "original_html": result["original_html"],
        "fix": {
            "fix_code": result["fix_code"],
            "explanation": result["explanation"],
            "llm_validated": result["llm_validated"],
            "rescan_validated": result["rescan_validated"],
            "status": result["status"],
            **(
                {"fix_generation_failed": True}
                if result["status"] == "fix_generation_failed"
                else {}
            ),
            **({"needs_review": True} if result["needs_review"] else {}),
            **({"detail": result["detail"]} if result["detail"] else {}),
        },
    }


@app.get("/", include_in_schema=False)
def index():
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/health")
def health():
    return {"status": "ok"}


@app.get("/usage")
def model_usage():
    """Which AI models were used, how often, how fast and what is left."""
    return usage.snapshot()


@app.get("/usage.js", include_in_schema=False)
def usage_script():
    return FileResponse(STATIC_DIR / "usage.js", media_type="text/javascript")


@app.get("/models", include_in_schema=False)
def models_page():
    return FileResponse(STATIC_DIR / "models.html")


@app.get("/models.js", include_in_schema=False)
def models_script():
    return FileResponse(STATIC_DIR / "models.js", media_type="text/javascript")


@app.get("/model_tests.json", include_in_schema=False)
def model_tests():
    """Scores from tools/benchmark_tiers.py, the fixed test tasks."""
    return FileResponse(STATIC_DIR / "model_tests.json")


@app.post("/scan/{scan_id}/{action}")
def control_scan(scan_id: str, action: Literal["pause", "resume", "stop"]):
    control = _controls.get(scan_id)
    if control is None:
        return JSONResponse(status_code=404, content={"error": "That scan is not running."})
    if action == "pause":
        control.go.clear()
    elif action == "stop":
        control.stop()
    else:
        control.go.set()
    return {"status": action}


@app.post("/scan")
async def scan(req: ScanRequest, request: Request):
    control = ScanControl()
    work = asyncio.ensure_future(run_in_threadpool(_run_scan, req, control))
    # a visitor who has left must not keep the server busy
    while not work.done():
        await asyncio.wait({work}, timeout=DISCONNECT_CHECK_S)
        if not work.done() and await request.is_disconnected():
            control.stop()
    return work.result()


def _run_scan(req: ScanRequest, control: ScanControl):
    try:
        assert_public_host(req.url)
    except SSRFBlocked as e:
        return JSONResponse(status_code=422, content={"error": str(e)})

    if not _scan_slots.acquire(blocking=False):
        return JSONResponse(
            status_code=429,
            content={"error": "The server is busy with other scans. Try again shortly."},
            headers={"Retry-After": "30"},
        )
    if req.scan_id:
        _controls[req.scan_id] = control
    try:
        with usage.scan_run(req.url) as run:
            report = fix_page(req.url, wait_turn=control.wait_turn)
            run.update(
                outcome="done",
                found=report["total_violations_found"],
                processed=report["violations_processed"],
                verified=sum(r["status"] == "verified" for r in report["results"]),
                fixes=[
                    (*r["model"], r["status"] == "verified")
                    for r in report["results"]
                    if r.get("model")
                ],
            )
    except (SSRFBlocked, PageTooHeavy) as e:
        return JSONResponse(status_code=422, content={"error": str(e)})
    except LLMUnavailable as e:
        logger.error("LLM unavailable while scanning %s: %s", req.url, e)
        return JSONResponse(
            status_code=502,
            content={"error": "The AI provider is unavailable or misconfigured."},
        )
    except ScanTimeout as e:
        return JSONResponse(status_code=504, content={"error": str(e)})
    except Exception:
        logger.exception("Unexpected failure scanning %s", req.url)
        return JSONResponse(status_code=502, content={"error": "The scan failed."})
    finally:
        if req.scan_id:
            _controls.pop(req.scan_id, None)
        _scan_slots.release()

    partial = {}
    if report.get("page_elements"):
        partial = {
            "partial": {
                "page_elements": report["page_elements"],
                "checked_elements": report["checked_elements"],
            }
        }
    if report.get("stopped_for_memory"):
        partial["stopped_for_memory"] = True
    if report.get("without_scripts"):
        partial["without_scripts"] = True
    return {
        **partial,
        "url": req.url,
        "wcag_level": "AA",
        "total_violations_found": report["total_violations_found"],
        "violations_processed": report["violations_processed"],
        "violations": [_violation_json(r) for r in report["results"]],
    }


@app.exception_handler(RequestValidationError)
async def validation_error_handler(request: Request, exc: RequestValidationError):
    return JSONResponse(
        status_code=422, content={"error": jsonable_encoder(exc.errors())}
    )
