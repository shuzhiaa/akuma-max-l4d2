"""Offline fixtures built for this project. No public hosts, DNS or game installations needed."""
import bz2
import io
import ipaddress
import json
import socket
import struct
import threading
import time
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
import unittest
import zlib
from unittest.mock import MagicMock, patch

from akuma_max import servers as svc


SIMPLE = b"\xff" * 4
QUERY = SIMPLE + b"\x54Source Engine Query\x00"
ENDPOINT = "192.0.2.40:27019"


def info(app_id=550, *, name="夜班测试房", level="fixture_roof", extra=b"", visibility=0):
    strings = b"".join(field.encode("utf-8") + b"\x00" for field in
                       (name, level, "left4dead2", "Local fixture"))
    return (b"I\x11" + strings + struct.pack("<HBBB", app_id, 3, 8, 1)
            + b"dl" + bytes((visibility, 1)) + b"3.0-test\x00" + extra)


def multi(payload, *, compressed=False, checksum=None, size=None, ident=907):
    prefix = b""
    if compressed:
        ident |= 1 << 31
        prefix = struct.pack("<II", len(payload) if size is None else size,
                             zlib.crc32(payload) if checksum is None else checksum)
        payload = bz2.compress(payload)
    mid = len(payload) // 2
    return [b"\xfe\xff\xff\xff" + struct.pack("<IBBH", ident, 2, i, 1248) + part
            for i, part in enumerate((prefix + payload[:mid], payload[mid:]))]


class InputTests(unittest.TestCase):
    def test_canonical_form_and_port(self):
        cases = {" LOCALhost ": "localhost:27015", "EXAMPLE.org:02711": "example.org:2711",
                 "[2001:db8:0:0::2]:27018": "[2001:db8::2]:27018",
                 "2001:db8::2": "[2001:db8::2]:27015",
                 "Bücher.example": "xn--bcher-kva.example:27015",
                 "192.168.1.22": "192.168.1.22:27015", "localhost.": "localhost.:27015"}
        for raw, expected in cases.items():
            with self.subTest(raw=raw):
                self.assertEqual(svc.normalize_address(raw), expected)

    def test_invalid_addresses_prevent_dns_and_socket(self):
        invalid = ["", "host:", "host:0", "host:65536", "host:１２", "127.1", "010.1.1.1",
                   "127.0.0.1\n", "0x7f.0.0.1", "host:27015;quit", "host/a", "a..b",
                   "steam://connect/127.0.0.1", "0.0.0.0", "[::]", "[224.0.0.1]",
                   "224.1.2.3", "255.255.255.255", "[::ffff:224.0.0.1]", "10.0.0.0/24",
                   "[2001:db8::1]oops", "a%3b", "h\u200bost", "a " * 160]
        with patch.object(svc.socket, "getaddrinfo") as dns, patch.object(svc.socket, "socket") as udp:
            for raw in invalid:
                with self.subTest(raw=raw), self.assertRaises(ValueError):
                    svc.query_server(raw)
            dns.assert_not_called()
            udp.assert_not_called()

    def test_validates_whole_import_without_network(self):
        with patch.object(svc.socket, "getaddrinfo") as dns:
            self.assertEqual(svc.parse_addresses("A.TEST, a.test:27015\r\n[::1]:27016；b.test"),
                             ["a.test:27015", "[::1]:27016", "b.test:27015"])
            for raw in ("", "good.test\nbad/path"):
                with self.assertRaises(ValueError):
                    svc.parse_addresses(raw)
            with self.assertRaises(ValueError):
                svc.parse_addresses("a.test;b.test", limit=1)
            dns.assert_not_called()

    def test_invalid_timeouts_never_open_socket(self):
        with patch.object(svc.socket, "socket") as udp:
            for timeout in (0, -1, 31, float("nan"), float("inf"), True, "2"):
                with self.assertRaises(ValueError):
                    svc.query_server(ENDPOINT, timeout)
            udp.assert_not_called()


class StatusTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(svc, "_probe_recent", OrderedDict()))
        self.udp = MagicMock()
        self.udp.__enter__.return_value = self.udp
        self.socket_factory = self.enterContext(patch.object(svc.socket, "socket", return_value=self.udp))
        self.dns = self.enterContext(patch.object(svc.socket, "getaddrinfo",
                                                  side_effect=AssertionError("unexpected DNS")))

    def tearDown(self):
        # A cancelled caller can leave before its UDP worker closes the socket.
        # Keep this fixture's clocks/network mocks in place until its own workers
        # finish; never patch another test's active-flight registry.
        fixture_keys = {ENDPOINT, "[::1]:27017", "example.test:27015"}
        with svc._PROBE_LOCK:
            closing = [job.done for key, job in svc._probe_active.items() if key in fixture_keys]
        for done in closing:
            self.assertTrue(done.wait(1.5), "synthetic probe did not finish before fixture teardown")

    def check(self, *packets, address=ENDPOINT, timeout=2.0):
        self.udp.recv.side_effect = packets
        return svc.query_server(address, timeout, reuse_for=0)

    def test_normal_reply_and_optional_fields(self):
        extra = (b"\xf1" + struct.pack("<HQH", 27002, 1, 27020) +
                 b"Fixture TV\x00coop,fixture\x00" + struct.pack("<Q", (42 << 32) + 550))
        row = self.check(SIMPLE + info(name="测试\u202e房\x04", extra=extra))
        self.assertEqual((row["name"], row["map"], row["players"], row["capacity"], row["bots"]),
                         ("测试房", "fixture_roof", 3, 8, 1))
        self.assertIsInstance(row["ping_ms"], int)
        self.assertGreaterEqual(row["ping_ms"], 0)
        self.assertEqual((row["address"], row["connect_address"], row["game_port"], row["tags"]),
                         (ENDPOINT, "192.0.2.40:27002", 27002, "coop,fixture"))
        self.assertEqual((row["app_id"], row["source"], row["sample_kind"]), (550, "a2s", "direct"))
        self.assertGreater(row["received_at"], 0)
        self.assertIs(row["reachable"], True)
        self.assertIs(row["has_password"], False)
        self.assertEqual(row["connect_port_source"], "advertised")
        self.udp.connect.assert_called_once_with(("192.0.2.40", 27019))
        self.udp.send.assert_called_once_with(QUERY)
        self.dns.assert_not_called()
        self.udp.__exit__.assert_called_once()

    def test_plain_info_without_extra_fields_keeps_query_port(self):
        row = self.check(SIMPLE + info())
        self.assertEqual(row["tags"], "")
        self.assertEqual(row["connect_address"], ENDPOINT)
        self.assertEqual(row["connect_port_source"], "assumed_query_port")

    def test_challenge_echo_same_socket_and_first_reply_latency(self):
        clock = [10.0]
        nonce = bytes((0, 225, 39, 127))
        events = iter(((0.014, SIMPLE + b"A" + nonce), (0.470, SIMPLE + info())))

        def receive(_):
            delay, packet = next(events)
            clock[0] += delay
            return packet

        self.udp.recv.side_effect = receive
        with patch.object(svc.time, "perf_counter_ns", side_effect=lambda: round(clock[0] * 1_000_000_000)):
            row = svc.query_server(ENDPOINT)
        self.assertEqual((row["ping_us"], row["ping_ms"]), (14000, 14))
        self.assertEqual([c.args[0] for c in self.udp.send.call_args_list], [QUERY, QUERY + nonce])
        self.socket_factory.assert_called_once()

    def test_malformed_and_repeat_challenges_not_followed_forever(self):
        for packets, count in [([SIMPLE + b"A\x00"], 1),
                               ([SIMPLE + b"A1234", SIMPLE + b"A5678"], 2)]:
            with self.subTest(count=count):
                self.udp.send.reset_mock()
                with self.assertRaises(svc.ServerQueryError):
                    self.check(*packets)
                self.assertEqual(self.udp.send.call_count, count)

    def test_invalid_header_truncation_or_non_l4d2_not_reported(self):
        for packet in [b"garbage", SIMPLE + b"I\x11unterminated",
                       SIMPLE + info()[:-1], SIMPLE + info(extra=b"\x80\x01"),
                       SIMPLE + info(app_id=440),
                       SIMPLE + info(extra=b"\x01" + struct.pack("<Q", 440))]:
            with self.subTest(packet=packet[-8:]), self.assertRaises(svc.ServerQueryError):
                self.check(packet)

    def test_source_split_reordered_with_duplicate_and_optional_inner_header(self):
        for inner in (b"", SIMPLE):
            for compressed in (False, True):
                with self.subTest(inner=inner, compressed=compressed):
                    first, last = multi(inner + info(), compressed=compressed)
                    row = self.check(last, last, first)
                    self.assertEqual(row["map"], "fixture_roof")

    def test_reject_mismatched_checksum_or_size_before_unbounded_inflate(self):
        for args in ({"checksum": 0}, {"size": 1}, {"size": 2 ** 25}):
            with self.subTest(args=args), self.assertRaises(svc.ServerQueryError):
                self.check(*multi(info(), compressed=True, **args))

    def test_reject_conflicting_parts_and_excess_part_count(self):
        a, b = multi(info())
        different = multi(info(), ident=333)[1]
        many = bytearray(a)
        many[8] = 255
        for packets in [(a, different), (a, a[:-1] + b"z", b), (bytes(many),)]:
            with self.assertRaises(svc.ServerQueryError):
                self.check(*packets)

    def test_absent_reply_and_missing_fragment_timeout_without_retry(self):
        for packets in [[socket.timeout()], [multi(info())[1], socket.timeout()]]:
            self.udp.send.reset_mock()
            with self.assertRaisesRegex(svc.QueryTimeout, "超时"):
                self.check(*packets, timeout=0.04)
            self.udp.send.assert_called_once_with(QUERY)

    def test_explicit_ipv6_endpoint(self):
        row = self.check(SIMPLE + info(), address="[::1]:27017")
        self.assertEqual(row["address"], "[::1]:27017")
        self.udp.connect.assert_called_once_with(("::1", 27017, 0, 0))

    def test_dns_prefers_one_valid_ipv4_not_multicast(self):
        self.dns.side_effect = None
        self.dns.return_value = [(socket.AF_INET6, 2, 17, "", ("2001:db8::1", 27015, 0, 0)),
                                 (socket.AF_INET, 2, 17, "", ("224.0.0.1", 27015)),
                                 (socket.AF_INET, 2, 17, "", ("192.0.2.64", 27015))]
        row = self.check(SIMPLE + info(), address="Example.test")
        self.assertEqual(row["address"], "example.test:27015")
        self.udp.connect.assert_called_once_with(("192.0.2.64", 27015))

    def test_blocked_dns_does_not_send_after_timeout(self):
        release = threading.Event()
        finished = threading.Event()

        def lookup(*_args, **_kwargs):
            release.wait(2)
            finished.set()
            return [(socket.AF_INET, 2, 17, "", ("192.0.2.64", 27015))]

        self.dns.side_effect = lookup
        try:
            with self.assertRaisesRegex(svc.ServerQueryError, "超时"):
                svc.query_server("example.test", timeout=0.03)
        finally:
            release.set()
        self.assertTrue(finished.wait(1))
        self.socket_factory.assert_not_called()


    def test_precancel_does_not_query_or_charge_directory_cooldowns(self):
        stop = threading.Event()
        stop.set()
        with patch.object(svc, "_open_json") as http:
            for action in (lambda: svc.query_server(ENDPOINT, cancel_event=stop),
                           lambda: svc.discover_server_rows("11.22.33.44", cancel_event=stop),
                           lambda: svc.community_servers(cancel_event=stop)):
                with self.assertRaises(svc.QueryCancelled) as caught:
                    action()
                self.assertEqual(caught.exception.code, "cancelled")
            self.assertFalse(http.called or self.dns.called or self.socket_factory.called)

    def test_private_or_unknown_password_report_is_not_public(self):
        locked = self.check(SIMPLE + info(visibility=1))
        unknown = self.check(SIMPLE + info(visibility=7))
        self.assertIs(locked["has_password"], True)
        self.assertIsNone(unknown["has_password"])
        self.assertEqual(svc.filter_servers([locked, unknown], available_only=True), [])

    def test_recent_measurement_reused_without_redating_or_inventing_ping(self):
        self.udp.recv.side_effect = [SIMPLE + info()]
        with patch.object(svc.time, "perf_counter_ns", side_effect=[40000000, 40230000]), \
             patch.object(svc.time, "time", return_value=1234.5):
            a = svc.query_server(ENDPOINT)
        a["name"] = "changed externally"
        b = svc.query_server(ENDPOINT)
        self.assertEqual((a["sample_kind"], b["sample_kind"]), ("direct", "cached"))
        self.assertEqual((b["received_at"], b["ping_us"], b["ping_ms"]), (1234.5, 230, 0))
        self.assertEqual(b["name"], "夜班测试房")
        self.udp.send.assert_called_once_with(QUERY)

    def test_result_after_deadline_never_becomes_a_live_sample(self):
        tick = [300.0]
        def overdue(_):
            tick[0] += 1.5
            return SIMPLE + info()
        self.udp.recv.side_effect = overdue
        with patch.object(svc.time, "monotonic", side_effect=lambda: tick[0]):
            with self.assertRaises(svc.QueryTimeout):
                svc.query_server(ENDPOINT, timeout=1)
        self.udp.send.assert_called_once_with(QUERY)

    def test_endpoint_failure_reused_without_fabricated_row(self):
        self.udp.recv.side_effect = ConnectionRefusedError("fixture unreachable")
        for _ in range(2):
            with self.assertRaises(svc.ServerQueryError):
                svc.query_server(ENDPOINT)
        self.udp.send.assert_called_once_with(QUERY)

    def _wait_for_joiners(self, n):
        deadline = time.monotonic() + 1.0
        while time.monotonic() < deadline:
            with svc._PROBE_LOCK:
                flight = svc._probe_active.get(ENDPOINT)
                if (flight is None and n == 0) or (flight is not None and flight.waiters == n):
                    return
            time.sleep(0.003)
        self.fail("fixture did not reach expected waiter count")

    def test_concurrent_duplicate_waiters_share_one_request_and_can_cancel_independently(self):
        entered, allow, stop_first = threading.Event(), threading.Event(), threading.Event()

        def hold(_):
            entered.set()
            allow.wait(1.4)
            return SIMPLE + info()

        self.udp.recv.side_effect = hold
        with ThreadPoolExecutor(max_workers=2) as pool:
            first = pool.submit(svc.query_server, ENDPOINT, cancel_event=stop_first)
            self.assertTrue(entered.wait(1))
            second = pool.submit(svc.query_server, ENDPOINT)
            try:
                self._wait_for_joiners(2)
                stop_first.set()
                with self.assertRaises(svc.QueryCancelled):
                    first.result(timeout=0.8)
            finally:
                allow.set()
            r = second.result(timeout=1)
            self.assertEqual((r["name"], r["sample_kind"]), ("夜班测试房", "shared"))
        self.udp.send.assert_called_once_with(QUERY)

    def test_cancel_then_immediate_retry_waits_for_old_socket_before_one_fresh_probe(self):
        first_read, release_old = threading.Event(), threading.Event()
        old_closed, retry_parked = threading.Event(), threading.Event()
        stop, retry_token = threading.Event(), threading.Event()
        fresh = MagicMock()
        fresh.__enter__.return_value = fresh
        fresh.recv.return_value = SIMPLE + info(name="fresh after cancel")
        old = self.udp
        old.__exit__.side_effect = lambda *_: old_closed.set() or False

        def delayed_old_read(_):
            first_read.set()
            release_old.wait(2)
            # Late challenge must not lead to a follow-up or a visible old result.
            return SIMPLE + b"A1234"

        old.recv.side_effect = delayed_old_read
        calls = []
        def make_socket(*_):
            calls.append(1)
            if len(calls) == 1:
                return old
            if not old_closed.is_set() or len(calls) > 2:
                raise AssertionError("overlapping or duplicate wire probe")
            return fresh

        self.socket_factory.side_effect = make_socket
        with ThreadPoolExecutor(max_workers=2) as pool:
            first = pool.submit(svc.query_server, ENDPOINT, cancel_event=stop)
            try:
                self.assertTrue(first_read.wait(1))
                stop.set()
                with self.assertRaises(svc.QueryCancelled):
                    first.result(timeout=0.8)
                with svc._PROBE_LOCK:
                    closing = svc._probe_active[ENDPOINT].done
                original_wait = svc._wait
                def watch(signal, deadline, token):
                    if signal is closing and token is retry_token:
                        retry_parked.set()
                    return original_wait(signal, deadline, token)
                with patch.object(svc, "_wait", side_effect=watch):
                    second = pool.submit(svc.query_server, ENDPOINT, 2, cancel_event=retry_token)
                    self.assertTrue(retry_parked.wait(0.8), "retry should wait for the closing socket")
                    self.assertEqual(len(calls), 1)
                    release_old.set()
                    row = second.result(timeout=1)
            finally:
                release_old.set()
        self.assertEqual((row["name"], row["sample_kind"]), ("fresh after cancel", "direct"))
        old.send.assert_called_once_with(QUERY)
        fresh.send.assert_called_once_with(QUERY)
        self.assertEqual(len(calls), 2)

    def test_last_cancelled_waiter_does_not_send_late_challenge_or_cache_a_result(self):
        entered, allow, stop = threading.Event(), threading.Event(), threading.Event()

        def late_challenge(_):
            entered.set()
            allow.wait(1.4)
            return SIMPLE + b"A1234"

        self.udp.recv.side_effect = late_challenge
        with ThreadPoolExecutor(max_workers=1) as pool:
            caller = pool.submit(svc.query_server, ENDPOINT, cancel_event=stop)
            self.assertTrue(entered.wait(1))
            stop.set()
            try:
                with self.assertRaises(svc.QueryCancelled):
                    caller.result(timeout=0.8)
            finally:
                allow.set()
        self._wait_for_joiners(0)
        self.udp.send.assert_called_once_with(QUERY)
        self.assertNotIn(ENDPOINT, svc._probe_recent)


class FilterTests(unittest.TestCase):
    def setUp(self):
        self.rows = [
            {"name": "A", "map": "m1", "players": 0, "capacity": 4},
            {"name": "B", "map": "arena_fixture", "players": 3, "capacity": 4},
            {"name": "c", "map": "m1", "tags": "cOoP,RpG", "players": 4, "capacity": 4},
            {"name": "unknown", "map": None, "players": None, "capacity": None}]

    def test_bounds_and_fullness_and_unknown_values(self):
        self.assertEqual([r["name"] for r in svc.filter_servers(self.rows)], ["A", "B", "c", "unknown"])
        self.assertEqual([r["name"] for r in svc.filter_servers(self.rows, 3, 4)], ["B", "c"])
        self.assertEqual([r["name"] for r in svc.filter_servers(self.rows, 0, 0)], ["A"])
        self.assertEqual([r["name"] for r in svc.filter_servers(self.rows, hide_full=True)], ["A", "B"])
        with self.assertRaises(ValueError):
            svc.filter_servers(self.rows, 4, 3)
        with self.assertRaises(ValueError):
            svc.filter_servers(self.rows, True)

    def test_keywords_are_literal_user_supplied_and_return_copies(self):
        rows = svc.filter_servers(self.rows, exclude_keywords=["  RPG  ", "ARENA_", "unknown"])
        self.assertEqual([r["name"] for r in rows], ["A"])
        rows[0]["players"] = 12
        self.assertEqual(self.rows[0]["players"], 0)
        self.assertEqual(len(svc.filter_servers(self.rows, exclude_keywords=".*")), 4)


    def test_available_is_ready_recent_open_not_full_not_unknown_or_guaranteed(self):
        now = 500.0
        good = {"source": "a2s", "received_at": 490, "reachable": True,
                "has_password": False, "players": 3, "capacity": 4, "name": "ok"}
        catalog = {**good, "source": "srcdslist", "received_at": 180, "name": "catalog"}
        bad = [{"query_state": x} for x in ("pending", "running", "failed", "cancelled")]
        bad += [{"received_at": 379}, {"received_at": 501}, {"received_at": float("nan")},
                {"source": "steam_directory"}, {"reachable": None}, {"has_password": True},
                {"has_password": None}, {"players": 4}, {"players": None}, {"capacity": None}]
        rows = [{**good, **bad_row} for bad_row in bad]
        rows += [good, catalog, {**catalog, "received_at": 139}]
        with patch.object(svc.time, "time", return_value=now):
            self.assertEqual([r["name"] for r in svc.filter_servers(rows, available_only=True)],
                             ["ok", "catalog"])

    def test_only_explicit_positive_rpg_evidence_never_guess_from_slots_or_map(self):
        positive = [{"name": "合家欢 ＲＰＧ服"}, {"name": "北区", "tags": "coOp,role-playing game"},
                    {"tags": "trial;ARPG"}, {"name": "角色扮演 / 体验"}]
        unclear = [{"name": "升级打怪", "map": "rpg_map", "capacity": 32}, {"tags": "warpgate"},
                   {"name": "非RPG"}, {"name": "NO-RPG"}, {"tags": "rpg:off"},
                   {"name": "不会说 RPG-free 就是 RPG"}, {"name": "不是 RPG", "tags": "rpg"}]
        for r in positive:
            self.assertIsInstance(svc.rpg_evidence(r), str)
        for r in unclear:
            self.assertIsNone(svc.rpg_evidence(r))
        self.assertEqual(svc.filter_servers(positive + unclear, rpg_mode="only"), positive)
        self.assertEqual(svc.filter_servers(positive + unclear, rpg_mode="exclude"), unclear)
        with self.assertRaises(ValueError):
            svc.filter_servers([], rpg_mode="guess")


class DirectoryTests(unittest.TestCase):
    # Used only inside an HTTP mock; no connection is made to this address or Valve.
    ip = "11.22.33.44"

    def setUp(self):
        self.transport = self.enterContext(patch.object(svc, "_open_json"))
        self.response = self.transport.return_value.__enter__.return_value
        self.response.status = 200
        self.enterContext(patch.object(svc, "_next_directory", float("-inf")))
        self.udp = self.enterContext(patch.object(svc.socket, "socket",
                                                  side_effect=AssertionError("no network in tests")))

    def test_only_matching_l4d2_query_addresses_returned_no_udp(self):
        records = [{"addr": self.ip + ":27018", "appid": 550, "gameport": 27017},
                   {"addr": self.ip + ":27018", "appid": "550"},
                   {"addr": "192.0.2.2:27015", "appid": 550}, {"addr": self.ip, "appid": 550},
                   {"addr": self.ip + ":27019", "appid": 440}, {"addr": None, "appid": 550}]
        self.response.read.return_value = json.dumps({"response": {"success": True,
                                                                    "servers": records}}).encode()
        self.assertEqual(svc.discover_servers(self.ip), [self.ip + ":27018"])
        self.transport.assert_called_once_with(
            "https://api.steampowered.com/ISteamApps/GetServersAtAddress/v1/?addr=11.22.33.44&format=json",
            4.0, "Steam 目录")
        self.transport.return_value.__exit__.assert_called_once()
        self.udp.assert_not_called()
        with self.assertRaises(svc.ServerQueryError):
            svc.discover_servers(self.ip)
        self.assertEqual(self.transport.call_count, 1)

    def test_detailed_steam_rows_preserve_game_port_and_mark_inference(self):
        records = [{"addr": self.ip + ":27016", "appid": 550},
                   {"addr": self.ip + ":27018", "appid": 550, "gameport": "27017"},
                   {"addr": self.ip + ":27018", "appid": 550}]
        self.response.read.return_value = json.dumps({"response": {"success": True,
                                                                    "servers": records}}).encode()
        unverified, reported = svc.discover_server_rows(self.ip)
        self.assertEqual(unverified["connect_port_source"], "assumed_query_port")
        self.assertEqual((reported["connect_address"], reported["game_port"], reported["connect_port_source"]),
                         (self.ip + ":27017", 27017, "steam_directory"))
        self.assertEqual(reported["address"], self.ip + ":27018")
        self.assertIsNone(reported["players"])
        self.assertIsNone(reported["ping_ms"])
        self.assertIsNone(reported["ping_us"])
        self.assertEqual(reported["sample_kind"], "directory")
        self.assertEqual(svc.filter_servers([reported], available_only=True), [])
        self.udp.assert_not_called()

    def test_public_ipv4_normalizer_is_pure(self):
        self.assertEqual(svc.normalize_public_ipv4(" " + self.ip + " "), self.ip)
        self.transport.assert_not_called()
        self.udp.assert_not_called()

    def test_private_or_non_numeric_address_never_disclosed(self):
        for ip in ("127.0.0.1", "10.1.2.3", "224.1.1.1", "169.254.1.1", "192.0.2.1", "192.0.0.8",
                   "0.0.0.0", "100.64.1.1", "example.test", "11.22.33.44:27015", "::1"):
            with self.subTest(ip=ip), self.assertRaises(ValueError):
                svc.discover_servers(ip)
        self.transport.assert_not_called()

    def test_response_and_size_bounds(self):
        records = [{"addr": self.ip + ":" + str(27100 + i), "appid": 550} for i in range(40)]
        self.response.read.return_value = json.dumps({"response": {"success": True,
                                                                    "servers": records}}).encode()
        ip = ipaddress.ip_address(self.ip)
        self.assertEqual(len(svc._directory_get(ip, 1)), 32)
        for content in (b"[]" , b"{" , b'{"response":{"success":false}}',
                        b'{"response":{"success":true,"servers":{}}}', b"X" * (128 * 1024 + 1)):
            self.response.read.return_value = content
            with self.assertRaises(svc.ServerQueryError):
                svc._directory_get(ip, 1)

    def test_http_error_or_empty_directory(self):
        self.response.read.return_value = b'{"response":{"success":true}}'
        self.assertEqual(svc._directory_get(ipaddress.ip_address(self.ip), 1), [])
        for status in (301, 403, 429, 500):
            self.response.status = status
            with self.subTest(status=status), self.assertRaisesRegex(svc.ServerQueryError, str(status)):
                svc._directory_get(ipaddress.ip_address(self.ip), 1)


def community_fixture(**changes):
    return {"ip": "11.22.33.44", "port": "27015", "reachable": True, "name": "试验房",
            "map_name": "test_roof", "players": 2, "max_players": 4, "bots": 1,
            "gametype": "fixture,GAME", "steam_relay": False, **changes}


class _MemoryResponse(io.BytesIO):
    status = 200

    def __init__(self, content, step=2 ** 20):
        super().__init__(content)
        self.step = step
        self.transferred = 0

    def read(self, count=-1):
        data = super().read(min(count, self.step) if count >= 0 else self.step)
        self.transferred += len(data)
        return data


class CommunityTests(unittest.TestCase):
    def setUp(self):
        self.transport = self.enterContext(patch.object(svc, "_open_json"))
        self.enterContext(patch.object(svc, "_community_cache", {}))
        self.enterContext(patch.object(svc, "_COMMUNITY_SLOT", threading.BoundedSemaphore(1)))
        self.enterContext(patch.object(svc, "_next_community", float("-inf")))
        self.udp = self.enterContext(patch.object(svc.socket, "socket",
                                                  side_effect=AssertionError("no game server")))
        self.dns = self.enterContext(patch.object(svc.socket, "getaddrinfo",
                                                  side_effect=AssertionError("no DNS")))

    def mock_data(self, data, step=16384):
        self.response = _MemoryResponse(json.dumps(data, ensure_ascii=False).encode(), step)
        self.transport.return_value = self.response

    def test_alias_catalog_source_utf8_and_no_fake_ping(self):
        self.mock_data([community_fixture(name="北\u202e方", port="027017") , community_fixture()],
                       step=3)
        rows = svc.community_servers()
        self.transport.assert_called_once_with("https://srcdslist.com/api/v1/quickplay/campaign/servers?game=l4d2",
                                               6.0, "社区目录 srcdslist")
        self.assertEqual(len(rows), 1)  # six-digit port discarded, not silently parsed
        row = rows[0]
        self.assertEqual((row["address"], row["connect_address"], row["players"], row["capacity"]),
                         ("11.22.33.44:27015", "11.22.33.44:27015", 2, 4))
        self.assertEqual((row["source"], row["name"], row["map"], row["mode"], row["ping_ms"]),
                         ("srcdslist", "试验房", "test_roof", "campaign", None))
        self.assertEqual((row["tags"], row["bots"]), ("fixture,GAME", 1))
        self.assertEqual(row["connect_port_source"], "community_directory")
        self.dns.assert_not_called()
        self.udp.assert_not_called()
        self.assertTrue(self.response.closed)

    def test_require_public_one_host_and_reachable_no_remote_links_or_controls(self):
        invalid = [community_fixture(ip=v) for v in ("127.0.0.1", "10.0.0.1", "224.1.2.3",
                                                     "::ffff:127.0.0.1", "192.0.0.8", "example.test",
                                                     "1.2.3.4;quit")]
        invalid += [community_fixture(players=True), community_fixture(max_players=-1),
                    community_fixture(port="27015/xyz"), community_fixture(steam_relay=True),
                    community_fixture(reachable=False), {"url": "https://example.test"}, []]
        self.mock_data(invalid + [community_fixture(name="A\u202eB"), community_fixture(name="dupe")])
        self.assertEqual([r["name"] for r in svc.community_servers("versus")], ["AB"])
        self.udp.assert_not_called()
        self.dns.assert_not_called()

    def test_invalid_provider_mode_or_timeout_does_not_contact_directory(self):
        for mode in (None, "", "coop/servers?url=invalid", "abc", "https://example.org"):
            with self.subTest(mode=mode), self.assertRaises(ValueError):
                svc.community_servers(mode)
        with self.assertRaises(ValueError):
            svc.community_servers(timeout=0)
        self.transport.assert_not_called()

    def test_cache_returns_copies_and_different_mode_obeys_global_cooldown(self):
        self.mock_data([community_fixture()])
        a = svc.community_servers("coop")
        a[0]["name"] = "changed"
        self.assertEqual(svc.community_servers("campaign")[0]["name"], "试验房")
        with self.assertRaisesRegex(svc.ServerQueryError, "频繁"):
            svc.community_servers("realism")
        self.transport.assert_called_once()

    def test_stops_reading_large_directory_after_128_and_keeps_order(self):
        data = [community_fixture(port=str(27000 + i), name="N" * 200) for i in range(900)]
        self.mock_data(data)
        rows = svc.community_servers("survival")
        self.assertEqual(len(rows), 128)
        self.assertTrue(rows[0]["address"].endswith(":27000"))
        self.assertTrue(rows[-1]["address"].endswith(":27127"))
        self.assertLess(self.response.transferred, 128 * 1024)
        self.assertTrue(self.response.closed)

    def test_cached_directory_uses_original_receipt_not_an_invented_live_measurement(self):
        self.mock_data([community_fixture(has_password=False)])
        with patch.object(svc.time, "time", return_value=200.0):
            original = svc.community_servers("coop")
        with patch.object(svc.time, "time", return_value=204.0):
            cached = svc.community_servers("campaign")
            self.assertEqual(svc.filter_servers(cached, available_only=True), cached)
        self.assertEqual(original[0]["sample_kind"], "directory")
        self.assertEqual((cached[0]["sample_kind"], cached[0]["received_at"]), ("cached", 200.0))
        self.assertIsNone(cached[0]["ping_ms"])
        self.assertIsNone(cached[0]["ping_us"])
        self.transport.assert_called_once()

    def test_cancelling_blocked_http_discards_late_directory_and_skips_cache(self):
        entered, release, finished = (threading.Event() for _ in range(3))
        stop = threading.Event()
        def hold(_mode, _timeout, token):
            entered.set()
            try:
                release.wait(1.5)
                svc._check_cancel(token)
                return [community_fixture()]
            finally:
                finished.set()
        with patch.object(svc, "_community_get", side_effect=hold) as work, ThreadPoolExecutor(1) as pool:
            caller = pool.submit(svc.community_servers, "campaign", 2, cancel_event=stop)
            self.assertTrue(entered.wait(1))
            stop.set()
            try:
                with self.assertRaises(svc.QueryCancelled):
                    caller.result(timeout=0.8)
            finally:
                release.set()
            self.assertTrue(finished.wait(1))
            work.assert_called_once()
        self.assertEqual(svc._community_cache, {})
        self.udp.assert_not_called()

    def test_provider_error_is_not_empty_or_a_manual_query(self):
        for raw in (b'{"error":"RATE_LIMITED"}', b"[{", b'[{"name":"\xff"}]',
                    b"[{}", b'[{"data":"' + b"x" * 40000, b"[{},]"):
            self.transport.return_value = _MemoryResponse(raw)
            with self.subTest(size=len(raw)), self.assertRaises(svc.ServerQueryError):
                svc._community_get("campaign", 1)
        self.mock_data([])
        self.assertEqual(svc._community_get("campaign", 1), [])
        self.udp.assert_not_called()



class TransportTests(unittest.TestCase):
    def test_default_proxy_capable_opener_uses_fixed_headers_and_denies_redirects(self):
        self.assertIsNone(svc._NoRedirect().redirect_request(None, None, 302, None, {}, "http://example.test"))
        url = "https://srcdslist.com/api/v1/quickplay/versus/servers?game=l4d2"
        with patch.object(svc, "build_opener") as factory:
            svc._open_json(url, 2, "目录")
            req = factory.return_value.open.call_args.args[0]
            self.assertEqual(req.full_url, url)
            self.assertEqual(req.get_method(), "GET")
            self.assertNotIn("Cookie", req.headers)
            self.assertNotIn("Authorization", req.headers)
            self.assertIsInstance(factory.call_args.args[0], svc._NoRedirect)
            self.assertEqual(factory.return_value.open.call_args.kwargs["timeout"], 2)

    def test_rate_limit_http_error_is_reported_without_retry(self):
        url = "https://srcdslist.com/api/v1/quickplay/versus/servers?game=l4d2"
        with patch.object(svc, "build_opener") as factory:
            factory.return_value.open.side_effect = svc.HTTPError(url, 429, "", {}, None)
            with self.assertRaisesRegex(svc.ServerQueryError, "429"):
                svc._open_json(url, 1, "目录")
            factory.return_value.open.assert_called_once()
