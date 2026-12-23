import json
import os
import time
import unittest
from unittest import mock

import requests
from fastapi.testclient import TestClient

from app import main, usage
from app.fixer import llm

CLOUDFLARE = "https://api.cloudflare.com/client/v4/accounts/secret-account/ai/v1"


def _reply(status, body=None, headers=None):
    response = mock.Mock(status_code=status, headers=headers or {})
    response.json.return_value = body or {
        "choices": [{"message": {"content": "hi"}}],
        "model": "real-model",
    }
    return response


class UsageTests(unittest.TestCase):
    def setUp(self):
        usage._events.clear()
        usage._runs.clear()
        llm._cooling_until.clear()
        llm._refusals.clear()
        routes = [
            llm._Route(llm._DEFAULT_BASE_URL, "gsk-secret-key", "first", True),
            llm._Route(CLOUDFLARE, "cf-secret-token", "second", False),
        ]
        for patcher in (
            mock.patch.dict(os.environ, {"DATABASE_URL": ""}),
            mock.patch.object(llm, "_routes", return_value=routes),
            mock.patch.object(llm, "on_call", usage.record),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def _chat_after_a_refusal(self):
        replies = [
            _reply(429),
            _reply(200, headers={
                "x-ratelimit-limit-requests": "1000",
                "x-ratelimit-remaining-requests": "998",
            }),
        ]
        with mock.patch.object(requests, "post", side_effect=replies):
            llm.llm_chat("private page text")

    def test_counts_each_attempt_and_the_switch(self):
        self._chat_after_a_refusal()
        data = usage.snapshot()
        models = {m["model"]: m for m in data["models"]}
        self.assertEqual(models["first"]["failed_day"], 1)
        self.assertEqual(models["second"]["ok_day"], 1)
        self.assertEqual(
            (models["second"]["remaining"], models["second"]["limit"]), (998, 1000)
        )
        self.assertGreater(models["first"]["resting_seconds"], 0)
        self.assertEqual(data["current"]["model"], "second")
        self.assertEqual(data["current"]["answered_by"], "real-model")
        switch = data["switches"][0]
        self.assertEqual(
            (switch["from"], switch["to"], switch["reason"]),
            ("Groq · first", "Cloudflare · second", "limit reached"),
        )

    def test_the_answer_holds_no_key_address_or_prompt(self):
        self._chat_after_a_refusal()
        response = TestClient(main.app).get("/usage")
        self.assertEqual(response.status_code, 200)
        text = json.dumps(response.json())
        for secret in ("secret", "private page text", "https://"):
            self.assertNotIn(secret, text)

    def test_names_the_model_being_asked_right_now(self):
        seen = []

        def answer(*args, **kwargs):
            seen.extend(usage.snapshot()["running"])
            return _reply(200)

        with mock.patch.object(requests, "post", side_effect=answer):
            llm.llm_chat("x")
        self.assertEqual(
            [(r["provider"], r["model"]) for r in seen], [("Groq", "first")]
        )
        self.assertEqual(usage.snapshot()["running"], [])

    def test_each_scan_is_summed_up_as_one_test(self):
        report = {
            "total_violations_found": 5,
            "violations_processed": 2,
            "results": [
                {
                    "rule_id": "image-alt", "wcag_criterion": "1.1.1",
                    "selector": "img", "severity": "critical",
                    "original_html": "<img>", "fix_code": 'alt=""',
                    "explanation": "x", "llm_validated": True,
                    "rescan_validated": True, "needs_review": False,
                    "detail": "", "status": status,
                }
                for status in ("verified", "manual_review")
            ],
        }

        def scan(url, wait_turn):
            self._chat_after_a_refusal()
            return report

        client = TestClient(main.app)
        with (
            mock.patch.object(main, "fix_page", side_effect=scan),
            mock.patch.object(main, "assert_public_host"),
        ):
            answer = client.post(
                "/scan", json={"url": "https://example.com/private?token=secret"}
            )
        self.assertEqual(answer.status_code, 200)
        usage.record({"host": "api.groq.com", "model": "first", "status": 200})

        (run,) = client.get("/usage").json()["runs"]
        self.assertEqual(
            (run["site"], run["outcome"], run["found"], run["verified"]),
            ("example.com", "done", 5, 1),
        )
        models = {m["model"]: (m["ok"], m["failed"]) for m in run["models"]}
        # the call made after the scan is not part of it
        self.assertEqual(models, {"first": (0, 1), "second": (1, 0)})
        self.assertNotIn("token", json.dumps(run))

    def test_a_failed_scan_is_kept_too(self):
        with (
            mock.patch.object(main, "fix_page", side_effect=RuntimeError("boom")),
            mock.patch.object(main, "assert_public_host"),
        ):
            answer = TestClient(main.app).post(
                "/scan", json={"url": "https://example.com"}
            )
        self.assertEqual(answer.status_code, 502)
        self.assertEqual(usage.snapshot()["runs"][0]["outcome"], "failed")

    def test_timeout_is_counted(self):
        with mock.patch.object(
            requests, "post",
            side_effect=[requests.exceptions.Timeout(), _reply(200)],
        ):
            llm.llm_chat("x")
        outcomes = [e["outcome"] for e in usage._events]
        self.assertEqual(outcomes, ["timed out", "ok"])

    def test_a_failing_counter_does_not_fail_the_call(self):
        with (
            mock.patch.object(llm, "on_call", side_effect=RuntimeError("boom")),
            mock.patch.object(requests, "post", return_value=_reply(200)),
        ):
            self.assertEqual(llm.llm_chat("x"), "hi")

    def test_documented_limit_counts_down(self):
        for _ in range(3):
            usage.record({"host": "openrouter.ai", "model": "a:free", "status": 200})
        usage.record({"host": "openrouter.ai", "model": "b:free", "status": 429})
        models = {m["model"]: m for m in usage.snapshot()["models"]}
        self.assertEqual(models["a:free"]["limit"], 50)
        self.assertEqual(models["a:free"]["remaining"], 46)  # shared by both
        self.assertEqual(
            models["b:free"]["limit_source"], "documented, shared by this service"
        )
        # refused for its limit: what is left is not known any more
        self.assertIsNone(models["b:free"]["remaining"])

    def test_unknown_limit_stays_unknown(self):
        usage.record({"host": "api.kilo.ai", "model": "free", "status": 200})
        models = {m["model"]: m for m in usage.snapshot()["models"]}
        self.assertIsNone(models["free"]["limit"])
        self.assertIsNone(models["free"]["remaining"])

    def test_every_limit_says_how_it_is_known(self):
        for host, model, status in (
            ("api.groq.com", "g", 200),
            ("api.z.ai", "glm-4.7-flash", 200),
            ("api.kilo.ai", "free", 200),
            ("api.kilo.ai", "free", 200),
            ("integrate.api.nvidia.com", "n", 429),
            ("api.cloudflare.com", "c", 200),
            ("api.cloudflare.com", "c", 429),
        ):
            usage.record({"host": host, "model": model, "status": status})
        models = {m["model"]: m for m in usage.snapshot()["models"]}
        said = {
            name: (models[name]["limit_note"], models[name]["limit_basis"])
            for name in ("glm-4.7-flash", "free", "n")
        }
        self.assertEqual(said, {
            "glm-4.7-flash": ("1 call at a time", "documented"),
            "free": ("200 calls an hour", "documented"),
            "n": ("Still unverified", "unverified"),
        })
        self.assertEqual(
            models["glm-4.7-flash"]["limit_estimate"], "at least 1 calls a day"
        )
        self.assertEqual(
            models["c"]["limit_estimate"],
            "about 1 calls a day before the service said no",
        )
        self.assertEqual(models["free"]["seen_day"], 2)
        self.assertEqual(models["n"]["failures"], {"limit reached": 1})

    def test_counts_the_verified_fixes_of_each_model(self):
        results = [
            {"model": ("api.groq.com", "first"), "status": "verified"},
            {"model": ("api.groq.com", "first"), "status": "not_verified"},
            {"model": None, "status": "verified"},
        ]
        with usage.scan_run("https://example.com") as run:
            usage.record({"host": "api.groq.com", "model": "first", "status": 200})
            run.update(outcome="done", fixes=[
                (*r["model"], r["status"] == "verified") for r in results if r["model"]
            ])
        (model,) = [m for m in usage.snapshot()["models"] if m["model"] == "first"]
        self.assertEqual((model["fixes"], model["verified"]), (2, 1))
        self.assertEqual([r["ok"] for r in model["recent"]], [1])

    def test_a_scan_can_be_paused_resumed_and_stopped(self):
        client = TestClient(main.app)
        scan_id = "a" * 32
        turns = []

        def scan(url, wait_turn):
            turns.append(wait_turn())
            self.assertEqual(client.post(f"/scan/{scan_id}/pause").status_code, 200)
            self.assertFalse(main._controls[scan_id].go.is_set())
            client.post(f"/scan/{scan_id}/resume")
            turns.append(wait_turn())
            client.post(f"/scan/{scan_id}/stop")
            turns.append(wait_turn())
            return {"total_violations_found": 0, "violations_processed": 0, "results": []}

        with (
            mock.patch.object(main, "fix_page", side_effect=scan),
            mock.patch.object(main, "assert_public_host"),
        ):
            answer = client.post(
                "/scan", json={"url": "https://example.com", "scan_id": scan_id}
            )
        self.assertEqual(answer.status_code, 200)
        self.assertEqual(turns, [True, True, False])
        self.assertEqual(client.post(f"/scan/{scan_id}/pause").status_code, 404)

    def test_a_scan_left_paused_stops_by_itself(self):
        control = main.ScanControl()
        control.go.clear()
        with mock.patch.object(main, "MAX_PAUSE_S", 0.01):
            self.assertFalse(control.wait_turn())

    def test_performance_page_and_its_files_are_served(self):
        client = TestClient(main.app)
        self.assertIn("All AI model performance", client.get("/models").text)
        self.assertIn("model_tests.json", client.get("/models.js").text)
        tests = client.get("/model_tests.json").json()
        self.assertEqual(tests["pass_marks"], {"simple": 4, "medium": 4, "complex": 3})
        self.assertTrue(all(m["provider"] and m["model"] for m in tests["models"]))

    def test_a_database_that_is_down_does_not_block_or_raise(self):
        url = "postgresql://user:pw@127.0.0.1:1/none"
        with mock.patch.dict(os.environ, {"DATABASE_URL": url}):
            started = time.monotonic()
            usage.record({"host": "api.groq.com", "model": "m", "status": 200})
            self.assertLess(time.monotonic() - started, 1)
            data = usage.snapshot()
        self.assertEqual(data["models"][0]["calls_day"], 1)

    def test_page_script_is_served(self):
        response = TestClient(main.app).get("/usage.js")
        self.assertEqual(response.status_code, 200)
        self.assertIn("usageNow", response.text)


if __name__ == "__main__":
    unittest.main()
