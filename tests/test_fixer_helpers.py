import io
import unittest
from unittest import mock

try:
    from app.fixer import fixer
except ImportError:
    fixer = None


@unittest.skipIf(fixer is None, "axe_playwright_python not installed")
class FixerHelperTests(unittest.TestCase):
    def test_sort_key_orders_severity_then_numeric_wcag(self):
        def pair(impact, tag):
            return ({"impact": impact, "tags": [tag]}, {})

        pairs = [
            pair("minor", "wcag111"),
            pair("critical", "wcag1410"),
            pair("critical", "wcag143"),
            pair("serious", "wcag111"),
        ]
        ordered = sorted(pairs, key=fixer._sort_key)
        self.assertEqual(
            [(p[0]["impact"], p[0]["tags"][0]) for p in ordered],
            [("critical", "wcag143"), ("critical", "wcag1410"),
             ("serious", "wcag111"), ("minor", "wcag111")],
        )

    def test_nested_targets_are_not_simple(self):
        self.assertTrue(fixer._is_simple_target({"target": ["#a"]}))
        self.assertFalse(fixer._is_simple_target({"target": ["iframe", "#a"]}))
        self.assertFalse(fixer._is_simple_target({"target": [["#host", "#in"]]}))

    def test_blank_image_detection(self):
        from PIL import Image

        def png(color_fn):
            img = Image.new("RGB", (20, 20), "white")
            color_fn(img)
            buf = io.BytesIO()
            img.save(buf, "PNG")
            return buf.getvalue()

        self.assertTrue(fixer.is_blank_image(png(lambda i: None)))
        self.assertFalse(
            fixer.is_blank_image(png(lambda i: i.putpixel((3, 3), (255, 0, 0))))
        )

    def test_resolve_target_keeps_http_urls_and_files_are_uris(self):
        self.assertEqual(
            fixer.resolve_target("https://example.com"), "https://example.com"
        )
        self.assertEqual(
            fixer.resolve_target("http://example.com"), "http://example.com"
        )
        self.assertTrue(fixer.resolve_target("test_pages/mixed.html").startswith("file://"))


@unittest.skipIf(fixer is None, "axe_playwright_python not installed")
class RequestGuardTests(unittest.TestCase):
    def _page(self):
        page = mock.Mock()
        session = page.context.new_cdp_session.return_value
        session.send.return_value = {"frameTree": {"frame": {"id": "main"}}}
        return page, session

    def test_redirect_hop_to_a_private_address_is_failed(self):
        (page, session), blocked = self._page(), []
        fixer._install_request_guard(page, blocked)
        on_paused = session.on.call_args.args[1]
        with mock.patch.object(
            fixer, "assert_public_host", side_effect=fixer.SSRFBlocked("no")
        ):
            on_paused(
                {
                    "requestId": "1",
                    "frameId": "main",
                    "resourceType": "Document",
                    "request": {"url": "http://internal.example/x"},
                }
            )
        self.assertEqual(session.send.call_args.args[0], "Fetch.failRequest")
        self.assertEqual(blocked, ["http://internal.example/x"])

    def _blocked_after(self, navigation: bool, parent_frame=None) -> list[str]:
        (page, _), route, blocked = self._page(), mock.Mock(), []
        fixer._install_request_guard(page, blocked)
        handle = page.route.call_args.args[1]
        route.request.url = "http://internal.example/x"
        route.request.is_navigation_request.return_value = navigation
        route.request.frame.parent_frame = parent_frame
        with mock.patch.object(
            fixer, "assert_public_host", side_effect=fixer.SSRFBlocked("no")
        ):
            handle(route)
        route.abort.assert_called_once()
        return blocked

    def test_blocked_page_navigation_is_recorded(self):
        self.assertEqual(self._blocked_after(True), ["http://internal.example/x"])

    def test_blocked_subresource_or_iframe_is_not_recorded(self):
        self.assertEqual(self._blocked_after(False), [])
        self.assertEqual(self._blocked_after(True, parent_frame=mock.Mock()), [])

    def _handled(self, resource_type: str, parent_frame=None, **limits):
        (page, _), route = self._page(), mock.Mock()
        fixer._install_request_guard(page, [], **limits)
        handle = page.route.call_args.args[1]
        route.request.url = "https://example.com/x"
        route.request.resource_type = resource_type
        route.request.is_navigation_request.return_value = resource_type == "document"
        route.request.frame.parent_frame = parent_frame
        with mock.patch.object(fixer, "assert_public_host"):
            handle(route)
        return route

    def test_frames_and_media_are_not_loaded(self):
        frame = self._handled("document", parent_frame=mock.Mock())
        frame.fulfill.assert_called_once()
        frame.continue_.assert_not_called()
        media = self._handled("media")
        media.abort.assert_called_once()
        media.continue_.assert_not_called()

    def test_only_page_and_style_are_loaded_when_memory_is_tight(self):
        for kind in ("script", "image", "xhr", "font"):
            left_out = []
            route = self._handled(kind, tight=lambda: True, left_out=left_out)
            route.abort.assert_called_once()
            self.assertEqual(left_out, [kind])
        for kind in ("document", "stylesheet"):
            self._handled(kind, tight=lambda: True).continue_.assert_called_once()

    def test_the_page_itself_and_its_images_are_loaded(self):
        for resource_type in ("document", "image", "stylesheet"):
            with self.subTest(resource_type):
                self._handled(resource_type).continue_.assert_called_once()


@unittest.skipIf(fixer is None, "axe_playwright_python not installed")
class ReloadDuringAuditTests(unittest.TestCase):
    def _audit(self, *outcomes):
        page = mock.MagicMock()
        page.evaluate.return_value = None  # small enough, nothing trimmed
        with mock.patch.object(fixer, "Axe") as axe:
            axe.return_value.run.side_effect = list(outcomes)
            return fixer._audit(page)

    def test_a_reloaded_page_is_audited_again(self):
        gone = fixer.PlaywrightError("Execution context was destroyed")
        done = mock.Mock(response={"violations": []})
        self.assertEqual(self._audit(gone, done), ([], None))

    def test_a_page_that_keeps_reloading_fails(self):
        gone = fixer.PlaywrightError("Execution context was destroyed")
        with self.assertRaises(fixer.PlaywrightError):
            self._audit(*[gone] * fixer.AUDIT_ATTEMPTS)


@unittest.skipIf(fixer is None, "axe_playwright_python not installed")
class FreezeTests(unittest.TestCase):
    SENT = "<html><body><main><h1>a</h1><p>b</p></main><script>x()</script></body></html>"

    def _shown(self, live: str) -> str:
        page = mock.MagicMock()
        page.url = "https://example.com/#top"
        page.evaluate.return_value = live
        with mock.patch.object(fixer, "_collect_garbage"):
            self.assertTrue(fixer._freeze(page, self.SENT))
        matches, fulfil = page.route.call_args.args
        self.assertTrue(matches("https://example.com/"))
        route = mock.MagicMock()
        fulfil(route)
        return route.fulfill.call_args.kwargs["body"]

    def test_a_page_its_scripts_emptied_is_shown_as_it_was_sent(self):
        shown = self._shown("<html><body></body></html>")
        self.assertIn("<h1>a</h1>", shown)
        self.assertNotIn("<script", shown)

    def test_a_page_that_still_has_its_content_is_copied(self):
        live = "<html><body><main><h1>live</h1><p>b</p></main></body></html>"
        self.assertEqual(self._shown(live), live)


class FreezeRetryTests(unittest.TestCase):
    def test_a_reload_while_trimming_is_tried_again(self):
        guard = mock.MagicMock()
        guard.tight.return_value = True
        reloaded = fixer.PlaywrightError("Execution context was destroyed")
        with (
            mock.patch.object(fixer, "_trim", side_effect=[reloaded, None]),
            mock.patch.object(fixer, "_freeze", return_value=True) as freeze,
        ):
            frozen = fixer._freeze_if_tight(mock.MagicMock(), guard, "sent")
        self.assertEqual(frozen, (True, None))
        freeze.assert_called_once()


class RescanTests(unittest.TestCase):
    """The verification rescan must not depend on how axe spells the target.

    Axe may describe the same element as '#email' on one run and as
    'form > input#email' on the next. Matching the target strings would miss
    a still-broken element and report the fix as verified.
    """

    def _axe_returning(self, violations):
        axe = mock.Mock()
        axe.run.return_value.response = {"violations": violations}
        return axe

    def test_rescan_is_scoped_to_the_element(self):
        page = mock.Mock()
        axe = self._axe_returning([])
        with mock.patch.object(fixer, "Axe", return_value=axe):
            fixer.rescan_and_check(page, "#email")
        axe.run.assert_called_once_with(page, "#email")

    def test_violations_on_the_element_are_returned(self):
        page = mock.Mock()
        axe = self._axe_returning([{"id": "label", "nodes": []}])
        with mock.patch.object(fixer, "Axe", return_value=axe):
            out = fixer.rescan_and_check(page, "#email")
        self.assertEqual(out, ["label"])

    def test_a_failed_rescan_never_counts_as_verified(self):
        page = mock.Mock()
        axe = mock.Mock()
        axe.run.side_effect = fixer.PlaywrightError("boom")
        with mock.patch.object(fixer, "Axe", return_value=axe):
            out = fixer.rescan_and_check(page, "#email")
        self.assertIn(fixer.RESCAN_FAILED, out)

    def test_decide_rejects_a_fix_when_the_rescan_failed(self):
        page = mock.Mock()
        result = {
            "rule_id": "label",
            "rescan_validated": False,
            "status": None,
            "detail": "",
        }
        with (
            mock.patch.object(
                fixer, "rescan_and_check", return_value=[fixer.RESCAN_FAILED]
            ),
            mock.patch.object(fixer, "revert_fix"),
        ):
            out = fixer._decide(page, "#email", "label", set(), result)
        self.assertFalse(out["rescan_validated"])
        self.assertEqual(out["status"], "not_verified")

    def test_decide_keeps_a_fix_that_cleared_the_rule(self):
        page = mock.Mock()
        result = {
            "rule_id": "label",
            "rescan_validated": False,
            "status": None,
            "detail": "",
        }
        with mock.patch.object(fixer, "rescan_and_check", return_value=[]):
            out = fixer._decide(page, "#email", "label", {"label"}, result)
        self.assertTrue(out["rescan_validated"])
        self.assertEqual(out["status"], "verified")

    def test_decide_reverts_a_fix_that_introduced_a_new_rule(self):
        page = mock.Mock()
        result = {
            "rule_id": "label",
            "rescan_validated": False,
            "status": None,
            "detail": "",
        }
        with (
            mock.patch.object(
                fixer, "rescan_and_check", return_value=["color-contrast"]
            ),
            mock.patch.object(fixer, "revert_fix"),
        ):
            out = fixer._decide(page, "#email", "label", set(), result)
        self.assertFalse(out["rescan_validated"])
        self.assertEqual(out["status"], "not_verified")
        self.assertIn("color-contrast", out["detail"])


@unittest.skipIf(fixer is None, "axe_playwright_python not installed")
class UnansweredIssueTests(unittest.TestCase):
    def _scan(self, answers):
        """Scan eight issues; `answers` says what the AI does for each one asked."""
        asked = []
        waiting = list(answers)

        def node(page, violation, node, ask_ai=True):
            result = fixer._new_result(violation, node, "llm")
            asked.append(ask_ai)
            if not ask_ai:
                result.update(
                    status="fix_generation_failed", detail=fixer.AI_SKIPPED_MESSAGE
                )
                return result
            answered = waiting.pop(0)
            if answered:
                result.update(status="verified", model=("host", "m"))
            else:
                result.update(status="fix_generation_failed", detail="used up")
            return result

        issues = [{"id": "label", "nodes": [{"target": [f"#a{i}"], "html": ""}
                                           for i in range(8)]}]
        with (
            mock.patch.object(fixer, "sync_playwright"),
            mock.patch.object(fixer, "Axe") as axe,
            mock.patch.object(fixer, "MAX_PAGE_ELEMENTS", 0),
            mock.patch.object(fixer, "fix_and_verify_node", side_effect=node),
        ):
            axe.return_value.run.return_value.response = {"violations": issues}
            report = fixer.fix_page("test_pages/mixed.html")
        return asked, report

    def test_a_blank_image_is_still_fixed_without_the_ai(self):
        violation = {"id": "image-alt", "tags": [], "help": "h"}
        node = {"target": ["#a"], "html": "<img>"}
        with (
            mock.patch.object(fixer, "rescan_and_check", side_effect=[["image-alt"], []]),
            mock.patch.object(fixer, "surrounding_context", return_value=None),
            mock.patch.object(fixer, "element_screenshot", return_value=b"png"),
            mock.patch.object(fixer, "is_blank_image", return_value=True),
            mock.patch.object(fixer, "generate_attribute_fix") as ai,
        ):
            result = fixer.fix_and_verify_node(
                mock.Mock(), violation, node, ask_ai=False
            )
        self.assertEqual(result["status"], "verified")
        ai.assert_not_called()

    def test_ai_is_not_asked_after_three_issues_with_no_answer(self):
        asked, report = self._scan([False, False, False])
        self.assertEqual(asked, [True] * 3 + [False] * 5)
        self.assertEqual(report["violations_processed"], 8)

    def test_an_answer_starts_the_count_again(self):
        asked, _ = self._scan([False, False, True, False, False, True, False, False])
        self.assertEqual(asked, [True] * 8)


if __name__ == "__main__":
    unittest.main()
