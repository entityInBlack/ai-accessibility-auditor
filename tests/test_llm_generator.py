import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import requests

from app.fixer import generator, llm

CTX = {
    "issue_type": "link-name",
    "rule_help": "Links must have discernible text",
    "wcag_criterion": "2.4.4",
    "failure_summary": "x",
    "original_html": '<a href="/cart"></a>',
    "surrounding": None,
}


def _resp(status, body=None, headers=None):
    r = requests.Response()
    r.status_code = status
    r.headers.update(headers or {})
    r._content = (body or "{}").encode()
    return r


OK_BODY = '{"choices":[{"message":{"content":"{\\"a\\":1}"}}]}'


def _isolate_config(case, env=None):
    """Point the module at a temporary .env and control the environment, so no
    test depends on the developer's own settings. Returns the .env path."""
    tmp = tempfile.TemporaryDirectory()
    case.addCleanup(tmp.cleanup)
    env_file = Path(tmp.name) / ".env"
    for patcher in (
        mock.patch.object(llm, "_ENV_FILE", env_file),
        mock.patch.object(llm, "_LOADED_FROM_FILE", {}),
        mock.patch.dict("os.environ", env or {}),
        mock.patch.dict(llm._cooling_until, clear=True),
        mock.patch.dict(llm._refusals, clear=True),
    ):
        patcher.start()
        case.addCleanup(patcher.stop)
    for name in (
        "LLM_API_KEY",
        "LLM_BASE_URL",
        "LLM_MODEL",
        "LLM_TIMEOUT",
        "LLM_FALLBACK_MODELS",
        "GEMINI_API_KEY",
        "GEMINI_MODELS",
        "OPENROUTER_API_KEY",
        "OPENROUTER_MODELS",
        "CLOUDFLARE_API_TOKEN",
        "CLOUDFLARE_ACCOUNT_ID",
        "CLOUDFLARE_MODELS",
        "SAMBANOVA_API_KEY",
        "SAMBANOVA_MODELS",
        "ZAI_API_KEY",
        "ZAI_MODELS",
        "NVIDIA_API_KEY",
        "NVIDIA_MODELS",
        "REQUESTY_API_KEY",
        "REQUESTY_MODELS",
        "CLOD_API_KEY",
        "CLOD_MODELS",
        "ROUTEWAY_API_KEY",
        "ROUTEWAY_MODELS",
        "SEALION_API_KEY",
        "SEALION_MODELS",
        "KEYLESS_PROVIDERS",
    ):
        if name not in (env or {}):
            os.environ.pop(name, None)
    return env_file


class LLMRetryTests(unittest.TestCase):
    def setUp(self):
        _isolate_config(self, {"LLM_API_KEY": "test-key"})
        s = mock.patch("time.sleep")
        self.sleep = s.start()
        self.addCleanup(s.stop)

    def test_retries_429_then_succeeds(self):
        os.environ["LLM_FALLBACK_MODELS"] = "none"
        with mock.patch(
            "requests.post", side_effect=[_resp(429), _resp(200, OK_BODY)]
        ) as post:
            self.assertEqual(llm.llm_json("p", {}), {"a": 1})
        self.assertEqual(post.call_count, 2)
        self.sleep.assert_called_once()

    def test_gives_up_after_max_attempts(self):
        os.environ["LLM_FALLBACK_MODELS"] = "none"
        with (
            mock.patch("requests.post", return_value=_resp(503)) as post,
            self.assertRaises(llm.LLMError),
        ):
            llm.llm_chat("p")
        self.assertEqual(post.call_count, llm.LLM_MAX_ATTEMPTS)

    def test_bad_key_is_unavailable_and_not_retried(self):
        with (
            mock.patch("requests.post", return_value=_resp(401)) as post,
            self.assertRaises(llm.LLMUnavailable),
        ):
            llm.llm_chat("p")
        self.assertEqual(post.call_count, 1)

    def test_retry_after_is_capped(self):
        wait = llm._backoff_seconds(_resp(429, headers={"Retry-After": "999"}), 1)
        self.assertEqual(wait, llm._MAX_BACKOFF_S)

    def test_missing_key(self):
        os.environ.pop("LLM_API_KEY")
        with self.assertRaises(llm.LLMUnavailable):
            llm.llm_chat("p")


class LLMFallbackTests(unittest.TestCase):
    def setUp(self):
        _isolate_config(self, {"LLM_API_KEY": "k", "LLM_MODEL": "openai/gpt-oss-120b"})
        sleeper = mock.patch.object(llm.time, "sleep")
        self.sleep = sleeper.start()
        self.addCleanup(sleeper.stop)

    def _models_called(self, post):
        return [c.kwargs["json"]["model"] for c in post.call_args_list]

    def test_switches_model_at_once_and_skips_it_afterwards(self):
        limited = _resp(429, headers={"Retry-After": "900"})
        answers = [limited, _resp(200, OK_BODY), _resp(200, OK_BODY)]
        seen = []

        def post(*args, **kwargs):
            seen.append(kwargs["json"]["model"])
            return answers.pop(0)

        with mock.patch("requests.post", side_effect=post):
            llm.llm_chat("p")
            llm.llm_chat("p")
        self.assertEqual(
            seen, ["openai/gpt-oss-120b", "openai/gpt-oss-20b", "openai/gpt-oss-20b"]
        )
        self.sleep.assert_not_called()

    def test_every_model_used_up_raises_quota_error_without_waiting(self):
        limited = _resp(429, headers={"Retry-After": "900"})
        with mock.patch("requests.post", return_value=limited) as post:
            with self.assertRaises(llm.LLMQuotaExceeded):
                llm.llm_chat("p")
            with self.assertRaises(llm.LLMQuotaExceeded):
                llm.llm_chat("p")
        self.assertEqual(post.call_count, 3)
        self.sleep.assert_not_called()

    def test_short_limit_on_every_model_is_bounded(self):
        limited = _resp(429, headers={"Retry-After": "0"})
        with (
            mock.patch("requests.post", return_value=limited) as post,
            self.assertRaises(llm.LLMQuotaExceeded),
        ):
            llm.llm_chat("p")
        self.assertEqual(post.call_count, 5)

    def test_one_request_stops_switching_after_its_time_is_up(self):
        os.environ["LLM_MODEL"] = "m0"
        os.environ["LLM_FALLBACK_MODELS"] = "m1,m2,m3,m4,m5,m6,m7"
        clock = [1000.0]

        def post(*args, **kwargs):
            clock[0] += 60  # every model is silent until the request times out
            raise requests.exceptions.Timeout

        with (
            mock.patch.object(llm.time, "monotonic", lambda: clock[0]),
            mock.patch("requests.post", side_effect=post) as sent,
            self.assertRaises(llm.LLMQuotaExceeded),
        ):
            llm.llm_chat("p")
        self.assertEqual(sent.call_count, 3)

    def test_every_model_gets_a_turn_before_any_is_tried_again(self):
        os.environ["LLM_MODEL"] = "m0"
        os.environ["LLM_FALLBACK_MODELS"] = "m1,m2,m3,m4,m5"
        clock = [1000.0]
        seen = []  # the payload is reused between calls, so note each model now

        def post(*args, **kwargs):
            seen.append(kwargs["json"]["model"])
            clock[0] += 6  # the first cool-downs end before the list does
            return _resp(200, OK_BODY) if seen[-1] == "m5" else _resp(429)

        with (
            mock.patch.object(llm.time, "monotonic", lambda: clock[0]),
            mock.patch("requests.post", side_effect=post),
        ):
            llm.llm_chat("p")
        self.assertEqual(seen, ["m0", "m1", "m2", "m3", "m4", "m5"])

    def test_model_that_keeps_refusing_is_left_alone_longer(self):
        os.environ["LLM_MODEL"] = "m0"
        os.environ["LLM_FALLBACK_MODELS"] = "m1"
        clock = [1000.0]
        seen = []

        def post(*args, **kwargs):
            seen.append(kwargs["json"]["model"])
            return _resp(200, OK_BODY) if seen[-1] == "m1" else _resp(429)

        with (
            mock.patch.object(llm.time, "monotonic", lambda: clock[0]),
            mock.patch("requests.post", side_effect=post),
        ):
            for at in (1000.0, 1015.0, 1030.0):
                clock[0] = at
                llm.llm_chat("p")
        # refused at 0 s (10 s rest) and at 15 s (20 s rest): not asked at 30 s
        self.assertEqual(seen, ["m0", "m1", "m0", "m1", "m1"])

    def test_fallbacks_can_be_turned_off(self):
        os.environ["LLM_FALLBACK_MODELS"] = "none"
        self.assertEqual(llm._models(llm._base_url()), ["openai/gpt-oss-120b"])

    def test_other_providers_get_no_groq_fallbacks(self):
        self.assertEqual(llm._models("https://example.com/v1"), ["openai/gpt-oss-120b"])

    def test_quota_reason_reaches_the_report(self):
        with mock.patch.object(
            generator, "llm_json", side_effect=llm.LLMQuotaExceeded("used up")
        ):
            self.assertEqual(generator.generate_fix(CTX).failure_reason, "used up")
            result = generator.generate_attribute_fix(CTX, "aria-label")
        self.assertTrue(result.fix_generation_failed)
        self.assertEqual(result.failure_reason, "used up")


class LLMProviderTests(unittest.TestCase):
    """A second company takes over when the first one is used up."""

    def setUp(self):
        _isolate_config(
            self,
            {
                "LLM_API_KEY": "groq-key",
                "LLM_FALLBACK_MODELS": "none",
                "GEMINI_API_KEY": "gemini-key",
                "GEMINI_MODELS": "g1",
                "OPENROUTER_API_KEY": "router-key",
                "OPENROUTER_MODELS": "r1",
            },
        )
        sleeper = mock.patch.object(llm.time, "sleep")
        sleeper.start()
        self.addCleanup(sleeper.stop)

    def _run(self, answers):
        calls = []

        def post(url, headers, json, timeout):
            calls.append((url.split("/")[2], headers["Authorization"], json["model"]))
            return answers.pop(0)

        with mock.patch("requests.post", side_effect=post):
            text = llm.llm_chat("p")
        return text, calls

    def test_next_company_gets_its_own_key(self):
        limited = _resp(429, headers={"Retry-After": "900"})
        _, calls = self._run([limited, _resp(200, OK_BODY)])
        self.assertEqual(calls[1][0], "generativelanguage.googleapis.com")
        self.assertEqual(calls[1][1:], ("Bearer gemini-key", "g1"))

    def test_a_broken_backup_is_skipped_not_fatal(self):
        limited = _resp(429, headers={"Retry-After": "900"})
        _, calls = self._run([limited, _resp(401), _resp(200, OK_BODY)])
        self.assertEqual([c[2] for c in calls], ["openai/gpt-oss-20b", "g1", "r1"])

    def test_a_removed_fallback_model_is_skipped(self):
        os.environ["LLM_FALLBACK_MODELS"] = "gone"
        limited = _resp(429, headers={"Retry-After": "900"})
        _, calls = self._run([limited, _resp(404), _resp(200, OK_BODY)])
        self.assertEqual(calls[2][2], "g1")

    def test_a_bad_main_key_is_still_reported(self):
        with self.assertRaises(llm.LLMUnavailable):
            self._run([_resp(401)])

    def test_a_busy_main_model_hands_over_at_once(self):
        _, calls = self._run([_resp(503), _resp(200, OK_BODY)])
        self.assertEqual([c[2] for c in calls], ["openai/gpt-oss-20b", "g1"])

    def test_a_silent_main_model_hands_over(self):
        for error in (requests.exceptions.Timeout, requests.exceptions.ConnectionError):
            with self.subTest(error=error.__name__):
                llm._cooling_until.clear()
                with mock.patch(
                    "requests.post", side_effect=[error(), _resp(200, OK_BODY)]
                ) as post:
                    llm.llm_chat("p")
                self.assertEqual(post.call_args.kwargs["json"]["model"], "g1")

    def test_main_model_error_is_kept_when_every_backup_fails_too(self):
        models = []

        def post(*args, **kwargs):  # the payload is reused, so copy the name now
            models.append(kwargs["json"]["model"])
            return _resp(503)

        with (
            mock.patch("requests.post", side_effect=post),
            self.assertRaisesRegex(llm.LLMError, "HTTP 503") as raised,
        ):
            llm.llm_chat("p")
        self.assertNotIsInstance(raised.exception, llm.LLMQuotaExceeded)
        self.assertEqual(models[:3], ["openai/gpt-oss-20b", "g1", "r1"])

    def test_a_backup_works_without_a_main_key(self):
        os.environ.pop("LLM_API_KEY")
        _, calls = self._run([_resp(200, OK_BODY)])
        self.assertEqual(calls[0][2], "g1")

    def test_cloudflare_needs_both_token_and_account(self):
        os.environ["CLOUDFLARE_API_TOKEN"] = "t"
        self.assertNotIn("cloudflare", str(llm._routes()))
        os.environ["CLOUDFLARE_ACCOUNT_ID"] = "abc"
        urls = {r.base_url for r in llm._routes()}
        self.assertIn("https://api.cloudflare.com/client/v4/accounts/abc/ai/v1", urls)

    def test_keyless_services_are_opt_in_and_send_no_key(self):
        self.assertNotIn("ovh", str(llm._routes()))
        os.environ["KEYLESS_PROVIDERS"] = "ovh"
        for name in ("LLM_API_KEY", "GEMINI_API_KEY", "OPENROUTER_API_KEY"):
            os.environ.pop(name)
        with mock.patch("requests.post", return_value=_resp(200, OK_BODY)) as post:
            llm.llm_chat("p")
        self.assertEqual(post.call_args.kwargs["headers"], {})
        self.assertIn("ovh.net", post.call_args.args[0])

    def test_code_fenced_json_is_accepted(self):
        with mock.patch.object(llm, "llm_chat", return_value='```json\n{"a": 1}\n```'):
            self.assertEqual(llm.llm_json("p", {}), {"a": 1})


class AddedProviderTests(unittest.TestCase):
    def setUp(self):
        _isolate_config(
            self,
            {
                "ZAI_API_KEY": "z",
                "CLOD_API_KEY": "c",
                "SEALION_API_KEY": "s",
                "SEALION_MODELS": "aisingapore/Qwen-SEA-LION-v5-27B",
            },
        )

    def test_a_model_that_failed_the_easy_test_is_asked_last(self):
        models = [r.model for r in llm._routes()]
        self.assertEqual(models[-1], "glm-4.6v-flash")
        self.assertIn("aisingapore/Qwen-SEA-LION-v5-27B", models)
        self.assertNotIn("gemma-4-26b-a4b-it-musica:free", models)  # no key for it

    def test_extra_fields_go_only_to_the_service_that_needs_them(self):
        plain = {"messages": [], "response_format": {"type": "json_object"}}
        sent = {r.model: llm._body(plain, r) for r in llm._routes()}
        self.assertEqual(sent["clod/gemma-4-31b-it"]["max_tokens"], 2000)
        self.assertIn("chat_template_kwargs", sent["aisingapore/Qwen-SEA-LION-v5-27B"])
        self.assertEqual(sent["glm-4.7-flash"], {**plain, "model": "glm-4.7-flash"})
        glyph = llm._Route("https://api.kilo.ai", "", "stealth/glyph-cluster", False)
        self.assertNotIn("response_format", llm._body(plain, glyph))


class SpreadTests(unittest.TestCase):
    def setUp(self):
        _isolate_config(
            self,
            {
                "LLM_API_KEY": "k",
                "LLM_MODEL": "openai/gpt-oss-20b",
                "LLM_FALLBACK_MODELS": "none",
                "GEMINI_API_KEY": "g",
                "GEMINI_MODELS": "little-tested",
            },
        )
        for patcher in (
            mock.patch.object(llm, "SPREAD_CALLS", True),
            mock.patch.object(llm, "_HEAD_START", 2),
            mock.patch.dict(llm._asked, clear=True),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_the_less_tested_model_goes_first_and_then_both_share(self):
        with mock.patch("requests.post", return_value=_resp(200, OK_BODY)) as post:
            for _ in range(5):
                llm.llm_chat("p")
        asked = [call.kwargs["json"]["model"] for call in post.call_args_list]
        new, old = "little-tested", "openai/gpt-oss-20b"
        self.assertEqual(asked, [new, new, old, new, old])


class LLMConfigTests(unittest.TestCase):
    """Settings are read on every call, so a .env file created or edited after
    the process started is picked up."""

    def setUp(self):
        self.env_file = _isolate_config(self)

    def test_env_file_created_after_start_is_picked_up(self):
        self.assertEqual(llm._api_key(), "")
        self.env_file.write_text("LLM_API_KEY=late-key\n")
        self.assertEqual(llm._api_key(), "late-key")

    def test_env_file_edit_replaces_the_value_loaded_at_start(self):
        os.environ["LLM_MODEL"] = "old/model"  # what load_dotenv() left behind
        llm._LOADED_FROM_FILE["LLM_MODEL"] = "old/model"
        self.env_file.write_text("LLM_MODEL=new/model\n")
        self.assertEqual(llm._model(), "new/model")

    def test_real_environment_wins_over_the_env_file(self):
        self.env_file.write_text("LLM_API_KEY=from-file\n")
        os.environ["LLM_API_KEY"] = "from-env"
        self.assertEqual(llm._api_key(), "from-env")

    def test_api_key_is_read_from_the_environment(self):
        with mock.patch.dict("os.environ", {"LLM_API_KEY": "from-env"}):
            self.assertEqual(llm._api_key(), "from-env")

    def test_base_url_is_read_from_the_environment(self):
        with mock.patch.dict("os.environ", {"LLM_BASE_URL": "https://example.com/v1/"}):
            self.assertEqual(llm._base_url(), "https://example.com/v1")

    def test_model_is_read_from_the_environment(self):
        with mock.patch.dict("os.environ", {"LLM_MODEL": "some/model"}):
            self.assertEqual(llm._model(), "some/model")

    def test_timeout_is_read_from_the_environment(self):
        with mock.patch.dict("os.environ", {"LLM_TIMEOUT": "12"}):
            self.assertEqual(llm._timeout(), 12)

    def test_invalid_timeout_falls_back_to_the_default(self):
        with mock.patch.dict("os.environ", {"LLM_TIMEOUT": "not-a-number"}):
            self.assertEqual(llm._timeout(), llm._DEFAULT_TIMEOUT)


class LLMImagePayloadTests(unittest.TestCase):
    """Images must reach the provider; dropping them silently would leave the
    prompt claiming a picture is attached when the model got none."""

    def setUp(self):
        _isolate_config(self, {"LLM_API_KEY": "test-key"})

    def test_images_are_sent_as_image_url_parts(self):
        with mock.patch(
            "requests.post", return_value=_resp(200, OK_BODY)
        ) as post:
            llm.llm_chat("look at this", images=["QUJD"])
        content = post.call_args.kwargs["json"]["messages"][0]["content"]
        self.assertIsInstance(content, list)
        self.assertEqual(content[0], {"type": "text", "text": "look at this"})
        self.assertEqual(content[1]["type"], "image_url")
        self.assertTrue(content[1]["image_url"]["url"].startswith("data:image/png;base64,"))

    def test_without_images_the_prompt_is_plain_text(self):
        with mock.patch(
            "requests.post", return_value=_resp(200, OK_BODY)
        ) as post:
            llm.llm_chat("plain prompt")
        content = post.call_args.kwargs["json"]["messages"][0]["content"]
        self.assertEqual(content, "plain prompt")


class GeneratorTests(unittest.TestCase):
    def setUp(self):
        p = mock.patch.object(generator, "SANITY_CHECK", False)
        p.start()
        self.addCleanup(p.stop)

    def _fix(self, fix_code):
        with mock.patch.object(
            generator, "llm_json", return_value={"fix_code": fix_code, "explanation": "e"}
        ):
            return generator.generate_fix(CTX)

    def test_safe_fix_accepted(self):
        r = self._fix('<a href="/cart" aria-label="Cart"></a>')
        self.assertFalse(r.fix_generation_failed)

    def test_unsafe_fixes_rejected(self):
        for bad in [
            '<a href="/cart" onclick="x()"></a>',
            '<img src=x onerror="x()">',
            '<a href="javascript:alert(1)">Cart</a>',
            "<script>alert(1)</script>",
            '<iframe src="/x"></iframe>',
        ]:
            with self.subTest(bad=bad):
                self.assertTrue(self._fix(bad).fix_generation_failed)

    def test_attribute_fix_cleans_value(self):
        with mock.patch.object(
            generator, "llm_json", return_value={"value": ' "Cart" ', "explanation": "e"}
        ):
            r = generator.generate_attribute_fix(CTX, "aria-label")
        self.assertEqual(r.attribute_value, "Cart")

    def test_attribute_value_with_markup_rejected(self):
        with mock.patch.object(
            generator, "llm_json", return_value={"value": "<b>x</b>", "explanation": "e"}
        ):
            self.assertTrue(
                generator.generate_attribute_fix(CTX, "aria-label").fix_generation_failed
            )

    def test_decorative_alt_becomes_empty(self):
        with mock.patch.object(
            generator, "llm_json", return_value={"value": "decorative", "explanation": "e"}
        ):
            r = generator.generate_attribute_fix(CTX, "alt")
        self.assertEqual(r.attribute_value, "")

    def test_unavailable_propagates(self):
        with (
            mock.patch.object(generator, "llm_json", side_effect=llm.LLMUnavailable("x")),
            self.assertRaises(llm.LLMUnavailable),
        ):
            generator.generate_fix(CTX)


if __name__ == "__main__":
    unittest.main()
