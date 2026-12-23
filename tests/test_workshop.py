"""Original, synthetic Steam responses. No real accounts, keys, subscriptions or network."""
import io
import json
import os
import threading
import time
import unittest
from unittest.mock import patch
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlsplit

from akuma_max import workshop as w


def file_row(ident, title="测试地图", app=550, **extra):
    return dict({"publishedfileid": str(ident), "result": 1,
                 "consumer_app_id": app, "title": title}, **extra)


def files(*rows):
    return {"publishedfiledetails": list(rows)}


def collection(ident, *children):
    return {"collectiondetails": [{"publishedfileid": str(ident), "result": 1,
                                   "children": list(children)}]}


class WorkshopTests(unittest.TestCase):
    def setUp(self):
        self.queue, self.sent = [], []

        def fake_open(req, timeout):
            self.sent.append((req, timeout))
            self.assertTrue(self.queue, "unexpected HTTP request")
            entry = self.queue.pop(0)
            if isinstance(entry, Exception):
                raise entry
            if isinstance(entry, bytes):
                return io.BytesIO(entry)
            return io.BytesIO(json.dumps({"response": entry}).encode("utf-8"))

        patcher = patch.object(w, "build_opener")
        opener = patcher.start()
        self.addCleanup(patcher.stop)
        opener.return_value.open.side_effect = fake_open

    @staticmethod
    def form(request):
        return parse_qs(request.data.decode("ascii"))

    def test_ids_and_steam_links(self):
        for input_id in (" 00123 ", "https://steamcommunity.com/sharedfiles/filedetails/?id=123&l=schinese",
                         "https://steamcommunity.com/workshop/filedetails?id=123",
                         "steam://url/CommunityFilePage/123"):
            with self.subTest(input=input_id):
                self.assertEqual(w.normalize_item_id(input_id), "123")
                self.assertEqual(w.item_url(input_id), "https://steamcommunity.com/sharedfiles/filedetails/?id=123")
                self.assertEqual(w.steam_client_url(input_id), "steam://url/CommunityFilePage/123")
        self.assertEqual(w.normalize_item_id(str((1 << 64) - 1)), str((1 << 64) - 1))
        self.assertFalse(self.sent)

    def test_rejects_ambiguous_or_non_steam_inputs_without_network(self):
        for value in [None, 4, "-7", "+7", "１２", str(1 << 64), "0", "x" * 2049,
                      "http://steamcommunity.com/sharedfiles/filedetails/?id=7",
                      "https://steamcommunity.com.example.test/sharedfiles/filedetails/?id=7",
                      "https://user@steamcommunity.com/sharedfiles/filedetails/?id=7",
                      "https://steamcommunity.com/sharedfiles/filedetails/?id=7&id=2",
                      "https://steamcommunity.com/other/?id=7", "steam://install/550"]:
            with self.subTest(value=value), self.assertRaises(w.WorkshopInputError):
                w.get_item(value)
        self.assertFalse(self.sent)

    def test_web_search_is_scoped_and_encoded(self):
        query = "港口 & a=1 #%"
        url = urlsplit(w.browse_url(query, collections=True))
        self.assertEqual((url.scheme, url.netloc, url.path), ("https", "steamcommunity.com", "/workshop/browse/"))
        self.assertEqual(parse_qs(url.query), {"appid": ["550"], "section": ["collections"],
                                              "searchtext": [query], "browsesort": ["textsearch"]})
        self.assertEqual(parse_qs(urlsplit(w.browse_url()).query)["section"], ["readytouseitems"])
        for bad in [None, "a" * 257, "a\x00b"]:
            with self.assertRaises(w.WorkshopInputError):
                w.browse_url(bad)
        self.assertFalse(self.sent)

    def test_item_uses_public_post_and_only_returns_safe_fields(self):
        self.queue.append(files(file_row(18, "  门\n港 ", app="550", creator_app_id=777,
                                         file_url="https://invalid.example/no-use")))
        with patch.dict(os.environ, {w.KEY_ENV: "sample-never-sent"}):
            row = w.get_item("18")
        self.assertEqual(row, {"id": "18", "title": "门 港", "app_id": 550,
                               "url": "https://steamcommunity.com/sharedfiles/filedetails/?id=18"})
        req, timeout = self.sent[0]
        self.assertEqual(req.full_url, "https://api.steampowered.com/ISteamRemoteStorage/GetPublishedFileDetails/v1/")
        self.assertEqual(req.get_method(), "POST")
        self.assertEqual(self.form(req), {"itemcount": ["1"], "publishedfileids[0]": ["18"]})
        self.assertNotIn("x-webapi-key", {k.lower() for k, _ in req.header_items()})
        self.assertGreater(timeout, 0)
        self.assertLessEqual(timeout, 8)

    def test_item_visibility_id_and_consumer_checks(self):
        for reply, message in [
            (files(file_row(20, app=999, creator_app_id=550)), "不属于"),
            (files(file_row(20, visibility=2)), "公开"),
            (files({"publishedfileid": "20", "result": 9}), "可见性"),
            (files(file_row(21)), "格式"),
            (files(file_row(20), file_row(20)), "格式"),
            (files({"publishedfileid": "20", "result": 1}), "格式"),
            (files({"publishedfileid": "20", "result": 84}), "返回码 84"),
        ]:
            self.queue.append(reply)
            with self.subTest(reply=reply), self.assertRaisesRegex(w.WorkshopError, message):
                w.get_item("20")
        self.queue.append(files(file_row(20, visibility="3")))
        self.assertEqual(w.get_item("20")["id"], "20")

    def test_collection_orders_deduplicates_and_filters_unavailable_and_other_games(self):
        self.queue.extend([
            files(file_row(70, "合集中枢")),
            collection(70, {"publishedfileid": "74", "sortorder": 3},
                       {"publishedfileid": "71", "sortorder": "0", "filetype": 2},
                       {"publishedfileid": "73", "sortorder": 2},
                       {"publishedfileid": "72", "sortorder": 1},
                       {"publishedfileid": "71", "sortorder": 9},
                       {"publishedfileid": "70", "sortorder": 4}),
            files(file_row(74, "海湾"), {"publishedfileid": "72", "result": 15},
                  file_row(73, app=99), file_row(71, "子合集链接")),
        ])
        result = w.get_collection("70")
        self.assertEqual([x["id"] for x in result], ["71", "74"])
        self.assertEqual([x["title"] for x in result], ["子合集链接", "海湾"])
        self.assertEqual(len(self.sent), 3)
        req = self.sent[1][0]
        self.assertEqual(req.full_url, "https://api.steampowered.com/ISteamRemoteStorage/GetCollectionDetails/v1/")
        self.assertEqual(self.form(req), {"collectioncount": ["1"], "publishedfileids[0]": ["70"]})
        self.assertEqual(self.form(self.sent[2][0])["itemcount"], ["4"])

    def test_collection_empty_private_oversize_and_malformed(self):
        for reply, message in [
            ({"collectiondetails": [{"publishedfileid": "70", "result": 9}]}, "合集"),
            (collection(70, {"publishedfileid": "x"}), "格式"),
            (collection(12), "格式"),
            (collection(70, *([{"publishedfileid": "71"}] * 1001)), "1000"),
        ]:
            self.queue.extend([files(file_row(70)), reply])
            with self.subTest(message=message), self.assertRaisesRegex(w.WorkshopError, message):
                w.get_collection("70")
        self.queue.extend([files(file_row(70)), {"collectiondetails": [{"publishedfileid": "70", "result": 1}]}])
        self.assertEqual(w.get_collection("70"), [])
        self.queue.append(files(file_row(70, app=999)))
        with self.assertRaisesRegex(w.WorkshopError, "不属于"):
            w.get_collection("70")
        self.assertFalse(self.queue)

    def test_collection_batches_without_returning_a_partial_result_on_failure(self):
        self.queue.extend([files(file_row(80)),
                           collection(80, {"publishedfileid": "81"}, {"publishedfileid": "82"}),
                           files(file_row(81)), URLError("offline")])
        with patch.object(w, "_BATCH", 1), self.assertRaisesRegex(w.WorkshopError, "网络"):
            w.get_collection("80")
        self.assertEqual(len(self.sent), 4)
        self.assertFalse(self.queue)

    def test_native_search_user_key_only_in_nonredirected_header(self):
        sample_key = "unit-test-not-a-credential"
        self.queue.extend([{"total": 2, "publishedfiledetails": [{"publishedfileid": "95"},
                                                                 {"publishedfileid": "93"}]},
                           files(file_row(93), file_row(95))])
        with patch.dict(os.environ, {w.KEY_ENV: sample_key}):
            result = w.search_items("地铁 & key=?", collections=True)
        self.assertEqual([row["id"] for row in result], ["95", "93"])
        req = self.sent[0][0]
        base = urlsplit(req.full_url)
        self.assertEqual((base.scheme, base.netloc, base.path),
                         ("https", "api.steampowered.com", "/IPublishedFileService/QueryFiles/v1/"))
        self.assertEqual(req.get_method(), "GET")
        self.assertNotIn(sample_key, req.full_url)
        self.assertNotIn(sample_key, req.headers.values())
        self.assertIn(sample_key, req.unredirected_hdrs.values())
        opts = json.loads(parse_qs(base.query)["input_json"][0])
        self.assertEqual((opts["appid"], opts["filetype"], opts["query_type"], opts["numperpage"]),
                         (550, 1, 12, 30))
        self.assertEqual(opts["search_text"], "地铁 & key=?")
        self.assertTrue(opts["ids_only"])
        self.assertNotIn(sample_key, dict(self.sent[1][0].header_items()).values())
        self.assertIsNone(w._NoRedirect().redirect_request(None, None, 302, "redirect", {}, "https://invalid.example"))

    def test_search_missing_key_empty_results_and_limit(self):
        with patch.dict(os.environ, {}, clear=True), self.assertRaisesRegex(w.WorkshopError, "网页搜索"):
            w.search_items("庭院")
        with patch.dict(os.environ, {w.KEY_ENV: "bad\nvalue"}), self.assertRaisesRegex(w.WorkshopError, "格式"):
            w.search_items("庭院")
        self.assertFalse(self.sent)
        self.queue.extend([{"total": 0}, {"publishedfiledetails": [{"publishedfileid": "7"}] * 31}])
        with patch.dict(os.environ, {w.KEY_ENV: "only-for-offline-tests"}):
            self.assertEqual(w.search_items(""), [])
            with self.assertRaisesRegex(w.WorkshopError, "格式"):
                w.search_items("庭院")
        self.assertEqual(len(self.sent), 2)

    def test_network_rate_limit_schema_and_size_errors(self):
        for entry, message in [
            (TimeoutError("private-internal-text"), "超时"),
            (URLError("private-internal-text"), "网络"),
            (HTTPError("unused", 429, "", {}, io.BytesIO()), "频繁"),
            (HTTPError("unused", 502, "", {}, io.BytesIO()), "HTTP 502"),
            (b'{}', "格式"), (b'not-json', "格式"), (b'\x80', "格式"),
            ({"result": 2}, "返回码 2"),
        ]:
            self.queue.append(entry)
            with self.subTest(message=message), self.assertRaisesRegex(w.WorkshopError, message) as caught:
                w.get_item("15")
            self.assertNotIn("private-internal-text", str(caught.exception))
        self.queue.append(b"0123456789")
        with patch.object(w, "_MAX_BYTES", 5), self.assertRaisesRegex(w.WorkshopError, "过大"):
            w.get_item("15")

    def test_stalled_dns_or_headers_do_not_hold_caller_or_grow_workers(self):
        gate = threading.BoundedSemaphore(2)
        release = threading.Event()
        workers, late_reads = [], []
        mocked = w.build_opener.return_value.open
        original_open = mocked.side_effect

        class LateResponse(io.BytesIO):
            def read1(self, size):
                late_reads.append(True)
                return super().read1(size)

        def stalled_open(req, timeout):
            workers.append(threading.current_thread())
            release.wait(4)  # simulate a resolver or header wait ignoring the socket timeout
            return LateResponse(b"never consumed")

        with patch.object(w, "_NETWORK_SLOTS", gate), patch.object(w, "_REQUEST_LIMIT", 0.2):
            mocked.side_effect = stalled_open
            try:
                start = time.monotonic()
                for _ in range(2):
                    with self.assertRaisesRegex(w.WorkshopError, "超时"):
                        w.get_item("15")
                with self.assertRaisesRegex(w.WorkshopError, "仍有 Steam 网络请求"):
                    w.get_item("15")
                self.assertLess(time.monotonic() - start, 2)
                self.assertEqual(len(workers), 2)
                self.assertTrue(all(t.daemon for t in workers))
                self.assertTrue(all(t.is_alive() for t in workers))
                self.assertIn("appid=550", w.browse_url())  # no network slot needed
            finally:
                release.set()
                for worker in workers:
                    worker.join(2)
                mocked.side_effect = original_open
            self.assertFalse(any(t.is_alive() for t in workers))
            self.assertFalse(late_reads)
            self.queue.append(files(file_row(15)))
            self.assertEqual(w.get_item("15")["app_id"], 550)

    def test_enclosing_deadline_also_bounds_an_unresponsive_body_read(self):
        release = threading.Event()
        readers = []
        mocked = w.build_opener.return_value.open

        class StalledBody(io.BytesIO):
            def read1(self, size):
                readers.append(threading.current_thread())
                release.wait(4)
                return super().read1(size)

        mocked.side_effect = lambda req, timeout: StalledBody(b"unneeded")
        try:
            start = time.monotonic()
            with self.assertRaisesRegex(w.WorkshopError, "超时"):
                w._request(w._DETAILS, {"itemcount": 1, "publishedfileids[0]": "15"}, start + 0.2)
            self.assertLess(time.monotonic() - start, 2)
            self.assertEqual(len(readers), 1)
            self.assertTrue(readers[0].is_alive())
        finally:
            release.set()
            for thread in readers:
                thread.join(2)
        self.assertFalse(any(t.is_alive() for t in readers))

    def test_start_failure_does_not_consume_a_network_lane(self):
        gate = threading.BoundedSemaphore(1)
        with patch.object(w, "_NETWORK_SLOTS", gate):
            with patch.object(w.Thread, "start", side_effect=RuntimeError("not started")):
                with self.assertRaisesRegex(w.WorkshopError, "无法启动"):
                    w.get_item("15")
            self.queue.append(files(file_row(15)))
            self.assertEqual(w.get_item("15")["id"], "15")

    def test_search_auth_failure_never_echoes_http_details(self):
        key = "fake-test-key"
        self.queue.append(HTTPError("unused", 403, key, {}, io.BytesIO()))
        with patch.dict(os.environ, {w.KEY_ENV: key}), self.assertRaisesRegex(w.WorkshopError, "密钥") as caught:
            w.search_items("合成场景")
        self.assertNotIn(key, str(caught.exception))


if __name__ == "__main__":
    unittest.main()
