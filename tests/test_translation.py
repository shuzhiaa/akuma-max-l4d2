"""Offline tests only: all provider requests are intercepted; no real content or API key."""
import io
import json
import os
import threading
import time
import unittest
from unittest.mock import patch
from urllib.error import HTTPError, URLError

from akuma_max import translation as t


def _example_record(title, body, **extra):
    return dict({"id": "15", "app_id": 550, "visibility": 0,
                 "url": "https://steamcommunity.com/sharedfiles/filedetails/?id=15",
                 "title": "DISPLAY ONLY", "original_title": title, "description": body},
                **extra)


def _translate_example(title, body, **options):
    return t.translate_public_item(_example_record(title, body), **options)


class TranslationTests(unittest.TestCase):
    def setUp(self):
        self.queue, self.sent = [], []
        mock_opener = patch.object(t, "build_opener")
        self.open = mock_opener.start().return_value.open
        self.addCleanup(mock_opener.stop)
        # Explicitly isolate both settings, even if a developer has real credentials.
        env = patch.dict(os.environ, {t.KEY_ENV: "", t.ENDPOINT_ENV: ""})
        env.start()
        self.addCleanup(env.stop)

        def fake(req, timeout):
            self.sent.append((req, timeout))
            self.assertTrue(self.queue, "unexpected request")
            result = self.queue.pop(0)
            if isinstance(result, BaseException):
                raise result
            data = result if isinstance(result, bytes) else json.dumps(result).encode("utf-8")
            return io.BytesIO(data)
        self.open.side_effect = fake

    def test_glossary_is_local_not_full_translation_or_reclassification(self):
        source = "First-aid kits for common infected. Common_Infected again; HUD, not HUDSON."
        hints = t.annotate_terms(source)
        self.assertEqual(hints, [("First-aid kits", "急救包"),
                                 ("common infected", "普通感染者"), ("HUD", "界面显示")])
        self.assertEqual(t.annotate_terms("特别的私有文件名.tmp"), [])
        self.assertEqual(t.annotate_terms("This sentence has no matching vocabulary."), [])
        self.assertIn("again", source)
        self.open.assert_not_called()

    def test_opt_in_is_exact_and_checked_before_network_or_keys(self):
        self.assertIn("无需密钥", str(self._config_error()))
        with patch.dict(os.environ, {t.KEY_ENV: "unit-test-credential:fx"}):
            for value in [False, None, "yes", 1]:
                with self.subTest(consent=value), self.assertRaisesRegex(t.TranslationError, "确认"):
                    _translate_example("Name", "Description", consent=value)
            self.assertEqual(t.provider_host(), "api-free.deepl.com")
        with patch.dict(os.environ, {t.KEY_ENV: "unit-test-credential"}):
            self.assertEqual(t.provider_host(), "api.deepl.com")
        self.open.assert_not_called()

    @staticmethod
    def _config_error():
        try:
            t.provider_host()
        except t.TranslationError as err:
            return err
        raise AssertionError("missing settings should not be accepted")

    def test_untrusted_or_changed_destination_rejected_without_transmission(self):
        for url in ["http://api-free.deepl.com/v2/translate", "https://api.deepl.com.evil.example/v2/translate",
                    "https://user@api.deepl.com/v2/translate", "https://api.deepl.com/v2/translate?key=leak",
                    "https://api.deepl.com/v2/usage", "https://127.0.0.1/v2/translate"]:
            with patch.dict(os.environ, {t.KEY_ENV: "synthetic", t.ENDPOINT_ENV: url}):
                with self.assertRaises(t.TranslationError):
                    t.provider_host()
                with self.assertRaises(t.TranslationError):
                    _translate_example("x", "", consent=True)
        with patch.dict(os.environ, {t.KEY_ENV: "synthetic:fx"}), self.assertRaisesRegex(t.TranslationError, "目的地"):
            _translate_example("x", "", consent=True, expected_host="api.deepl.com")
        self.open.assert_not_called()

    def test_only_selected_text_and_target_sent_key_is_header_and_original_is_separate(self):
        title, body = "Example asset", "Sentence one.\n  Sentence two."
        self.queue.append({"translations": [{"text": "示例资源"}, {"text": "第一句。\n第二句。"}]})
        key = "unit-test:fx"
        with patch.dict(os.environ, {t.KEY_ENV: key, "STEAM_WEB_API_KEY": "unused-secret",
                                     "USERPROFILE": "unused-machine-path"}):
            translated = _translate_example(title, body, consent=True, expected_host=t.provider_host())
        self.assertEqual(translated, {"title_zh": "示例资源", "description_zh": "第一句。\n第二句。"})
        self.assertEqual(body, "Sentence one.\n  Sentence two.")
        req, timeout = self.sent[0]
        self.assertEqual(req.get_method(), "POST")
        self.assertEqual(req.full_url, "https://api-free.deepl.com/v2/translate")
        self.assertEqual(json.loads(req.data), {"text": [title, body], "target_lang": "ZH-HANS"})
        self.assertNotIn(key.encode(), req.data)
        self.assertNotIn("Authorization", req.headers)
        self.assertEqual(req.unredirected_hdrs["Authorization"], "DeepL-Auth-Key " + key)
        self.assertIsNone(t._NoRedirect().redirect_request(None, None, 302, "", {}, "https://elsewhere.invalid"))
        self.assertGreater(timeout, 0)
        self.assertLessEqual(timeout, 9)
        self.assertEqual(len(self.sent), 1)

    def test_unlisted_unknown_restricted_or_lookalike_visibility_never_reaches_provider(self):
        for visibility in (None, 1, 2, 3, 4, False, "", "0"):
            rec = _example_record("source", "source", visibility=visibility)
            with self.subTest(visibility=visibility):
                with self.assertRaisesRegex(t.TranslationError, "明确列为公开"):
                    t.public_item_texts(rec)
                with patch.object(t, "_config", side_effect=AssertionError("must not access provider")), self.assertRaises(t.TranslationError):
                    t.translate_public_item(rec, consent=True)
        absent = _example_record("source", "source")
        del absent["visibility"]
        with self.assertRaisesRegex(t.TranslationError, "明确列为公开"):
            t.translate_public_item(absent, consent=True)
        self.assertEqual(t.annotate_terms("medkit"), [("medkit", "急救包")])
        self.open.assert_not_called()

    def test_restricts_source_and_never_uses_display_or_localized_title_in_payload(self):
        for bad in ({"app_id": 999}, {"id": "16"}, {"url": "file:///local"}, {"original_title": None}):
            with self.assertRaises(t.TranslationError):
                t.translate_public_item(_example_record("source", "description", **bad), consent=True)
        self.open.assert_not_called()
        rec = _example_record("", "Source body only.", steam_title_zh="localized",
                              steam_description_zh="never send localized text")
        self.assertEqual(t.public_item_texts(rec), ("", "Source body only."))
        self.queue.append({"translations": [{"text": "原说明的译文"}]})
        with patch.dict(os.environ, {t.KEY_ENV: "synthetic:fx"}):
            translated = t.translate_public_item(rec, consent=True, expected_host="api-free.deepl.com")
        self.assertEqual(json.loads(self.sent[0][0].data)["text"], ["Source body only."])
        self.assertEqual(translated["title_zh"], "")

    def test_missing_field_is_not_billed_or_fabricated(self):
        with patch.dict(os.environ, {t.KEY_ENV: "synthetic"}):
            for title, body, expected in [
                ("", "body", {"title_zh": "", "description_zh": "译文"}),
                ("title", "", {"title_zh": "译文", "description_zh": ""}),
            ]:
                self.queue.append({"translations": [{"text": "译文"}]})
                self.assertEqual(_translate_example(title, body, consent=True), expected)
                self.assertEqual(json.loads(self.sent[-1][0].data)["text"], [title or body])

    def test_invalid_empty_or_oversize_text_does_not_send_partial_contents(self):
        with patch.dict(os.environ, {t.KEY_ENV: "test"}):
            for title, body in [(" ", "\t"), ("", "x"*24001), (None, "x"), ("bad\ud800", ""),
                                ("\x00"*24000, "")]:
                with self.assertRaises(t.TranslationError):
                    _translate_example(title, body, consent=True)
        with patch.dict(os.environ, {t.KEY_ENV: "test\ninvalid"}), self.assertRaises(t.TranslationError):
            _translate_example("x", "", consent=True)
        self.open.assert_not_called()

    def test_rejected_rate_limited_oversize_and_malformed_providers_sanitized_without_retry(self):
        private_detail = "private-test-text-never-display"
        for item, message in [
            (HTTPError("unused", 403, private_detail, {}, io.BytesIO()), "密钥"),
            (HTTPError("unused", 429, private_detail, {}, io.BytesIO()), "配额"),
            (HTTPError("unused", 456, private_detail, {}, io.BytesIO()), "配额"),
            (HTTPError("unused", 307, private_detail, {}, io.BytesIO()), "HTTP 307"),
            (URLError(private_detail), "连接"), (TimeoutError(private_detail), "超时"),
            (b"No JSON", "格式"), ({"translations": [{"text": private_detail}, {"text": "extra"}]}, "格式"),
            ({"translations": [{"text": None}]}, "格式"),
            ({"translations": [{"text": "\ud800"}]}, "格式"),
        ]:
            self.queue.append(item)
            before = len(self.sent)
            with patch.dict(os.environ, {t.KEY_ENV: private_detail}), self.assertRaisesRegex(t.TranslationError, message) as result:
                _translate_example("original asset", "", consent=True)
            self.assertEqual(len(self.sent), before + 1)
            self.assertNotIn(private_detail, str(result.exception))
        self.queue.append(b"123456")
        with patch.dict(os.environ, {t.KEY_ENV: "test"}), patch.object(t, "_MAX_REPLY", 5), self.assertRaisesRegex(t.TranslationError, "过大"):
            _translate_example("t", "", consent=True)

    def test_hung_provider_does_not_hold_ui_queue_or_duplicate_billable_post(self):
        held = threading.Event()
        workers = []
        def hang(req, timeout):
            workers.append(threading.current_thread())
            held.wait(4)
            return io.BytesIO(b'{"translations":[{"text":"late"}]}')
        self.open.side_effect = hang
        with patch.dict(os.environ, {t.KEY_ENV: "test"}), patch.object(t, "_LIMIT", 0.2):
            try:
                start = time.monotonic()
                with self.assertRaisesRegex(t.TranslationError, "未|不会自动重试"):
                    _translate_example("1", "", consent=True)
                with self.assertRaisesRegex(t.TranslationError, "处理中"):
                    _translate_example("2", "", consent=True)
                self.assertLess(time.monotonic() - start, 2)
                self.assertEqual(len(workers), 1)
                self.assertTrue(workers[0].daemon)
            finally:
                held.set()
                for worker in workers:
                    worker.join(2)

if __name__ == "__main__":
    unittest.main()
