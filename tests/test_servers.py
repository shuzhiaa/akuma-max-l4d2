"""Offline fixtures built for this project. No public hosts, DNS or game installations needed."""
import bz2
import io
import ipaddress
import json
import socket
import struct
import threading
import unittest
import zlib
from unittest.mock import MagicMock, patch

from akuma_max import servers as svc


SIMPLE = b"\xff" * 4
QUERY = SIMPLE + b"\x54Source Engine Query\x00"
ENDPOINT = "192.0.2.40:27019"


def info(app_id=550, *, name="夜班测试房", level="fixture_roof", extra=b""):
    strings = b"".join(field.encode("utf-8") + b"\x00" for field in
                       (name, level, "left4dead2", "Local fixture"))
    return (b"I\x11" + strings + struct.pack("<HBBB", app_id, 3, 8, 1)
            + b"dl\x00\x01" + b"3.0-test\x00" + extra)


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
        self.udp = MagicMock()
        self.udp.__enter__.return_value = self.udp
        self.socket_factory = self.enterContext(patch.object(svc.socket, "socket", return_value=self.udp))
        self.dns = self.enterContext(patch.object(svc.socket, "getaddrinfo",
                                                  side_effect=AssertionError("unexpected DNS")))

    def check(self, *packets, address=ENDPOINT):
        self.udp.recv.side_effect = packets
        return svc.query_server(address)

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
        self.assertEqual(row["app_id"], 550)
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
        with patch.object(svc.time, "monotonic", side_effect=lambda: clock[0]):
            row = svc.query_server(ENDPOINT)
        self.assertEqual(row["ping_ms"], 14)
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
            with self.assertRaisesRegex(svc.ServerQueryError, "超时"):
                self.check(*packets)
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
