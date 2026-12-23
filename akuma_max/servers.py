"""Small, on-demand Left 4 Dead 2 server browser client.

Wire references: https://developer.valvesoftware.com/wiki/Server_queries and
https://steamcommunity.com/discussions/forum/14/2974028351344359625/ .
Directories: https://partner.steamgames.com/doc/webapi/ISteamApps#GetServersAtAddress
and the explicitly selected independent community catalog https://srcdslist.com/api .
Importing this module, normalizing addresses and filtering make no network requests.
"""
from __future__ import annotations

import bz2
import codecs
import http.client
import ipaddress
import json
import math
import re
import socket
import struct
import threading
import time
import unicodedata
import zlib
from collections import OrderedDict
from collections.abc import Iterable, Mapping
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, Request, build_opener


class ServerQueryError(OSError):
    """The chosen server or directory could not supply a usable reply."""


class QueryCancelled(ServerQueryError):
    """The caller no longer wants the result. Recognized by the work queue."""
    code = "cancelled"


class QueryTimeout(ServerQueryError):
    code = "timeout"


class QueryBusy(ServerQueryError):
    code = "busy"


# A cooperative wait slice, not a network retry interval. It never resends traffic.
_CANCEL_SLICE = 0.05
_PROBE_LOCK = threading.Lock()
_probe_active = {}
_probe_recent = OrderedDict()


_SIMPLE = b"\xff\xff\xff\xff"
_SPLIT = b"\xfe\xff\xff\xff"
_INFO = _SIMPLE + b"TSource Engine Query\0"
_APP = 550
_MAX_BYTES = 128 * 1024
_MAX_PARTS = 32
_DNS_SLOTS = threading.BoundedSemaphore(4)
_DIRECTORY_SLOT = threading.BoundedSemaphore(1)
_DIRECTORY_LOCK = threading.Lock()
_next_directory = -math.inf
_COMMUNITY_SLOT = threading.BoundedSemaphore(1)
_COMMUNITY_LOCK = threading.Lock()
_next_community = -math.inf
_community_cache = {}
COMMUNITY_MODES = ("campaign", "realism", "versus", "survival", "scavenge", "competitive",
                   "more-players", "custom-campaign", "sourcecraft")
_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")
_NUMERIC_LABEL = re.compile(r"(?:[0-9]+|0x[0-9a-f]+)")


def _unicast(ip):
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    return not (ip.is_multicast or ip.is_unspecified or
                ip == ipaddress.IPv4Address("255.255.255.255"))


def _endpoint(host, port):
    return f"[{host}]:{port}" if ":" in host else f"{host}:{port}"


def _parts(address):
    if not isinstance(address, str) or not 0 < len(address) <= 300:
        raise ValueError("请输入一个服务器地址。")
    # Reject invisible characters before stripping spaces, including CR/LF from commands.
    if any(unicodedata.category(c).startswith("C") for c in address):
        raise ValueError("地址中不能含有控制字符。")
    s = address.strip()
    if not s or any(c.isspace() or c in "/\\@?#%;&\"'=" for c in s):
        raise ValueError("只接受主机或 IP 地址，可带 :端口；不要粘贴命令或链接。")
    port_text = None
    bracketed = s.startswith("[")
    if bracketed:
        m = re.fullmatch(r"\[([^\[\]]+)\](?::([0-9]{1,5}))?", s)
        if not m:
            raise ValueError("IPv6 请写作 [地址]:端口。")
        host, port_text = m.groups()
    elif s.count(":") == 1:
        host, port_text = s.split(":")
    else:
        host = s
    if port_text is not None and not re.fullmatch(r"[0-9]{1,5}", port_text):
        raise ValueError("端口必须是 1 至 65535 的整数。")
    port = 27015 if port_text is None else int(port_text)
    if not 1 <= port <= 65535:
        raise ValueError("端口超出范围（1 至 65535）。")
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        if bracketed or ":" in host:
            raise ValueError("IPv6 地址无效。") from None
        try:
            host = host.encode("idna").decode("ascii").lower()
        except UnicodeError:
            raise ValueError("主机名无效。") from None
        labels = host.removesuffix(".").split(".")
        if (len(host.removesuffix(".")) > 253 or
                not all(_LABEL.fullmatch(label) for label in labels) or
                all(_NUMERIC_LABEL.fullmatch(label) for label in labels)):
            raise ValueError("主机名或 IPv4 地址无效。")
    else:
        if bracketed and ip.version != 6:
            raise ValueError("只有 IPv6 使用方括号。")
        if not _unicast(ip):
            raise ValueError("请输入单个服务器，不支持广播、多播或未指定地址。")
        host = str(ip)
    return host, port


def normalize_address(address: str) -> str:
    """Canonical host:query-port; IPv6 uses brackets and the default port is 27015."""
    return _endpoint(*_parts(address))


def parse_addresses(text: str, *, limit: int = 64) -> list[str]:
    """Validate the entire paste before importing. One endpoint per line or comma/semicolon."""
    if not isinstance(text, str) or len(text) > 32768:
        raise ValueError("粘贴的地址列表过长或格式无效。")
    if type(limit) is not int or not 1 <= limit <= 64:
        raise ValueError("一次导入上限须为 1 至 64。")
    result = {}
    for item in re.split(r"[\r\n,，;；]+", text):
        if item.strip():
            addr = normalize_address(item.strip())
            result[addr] = None
            if len(result) > limit:
                raise ValueError(f"一次最多导入 {limit} 个不同的服务器。")
    if not result:
        raise ValueError("未找到服务器地址。")
    return list(result)


def _seconds(timeout):
    if (isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or
            not 0 < timeout <= 30):
        raise ValueError("超时应大于 0 秒且不超过 30 秒。")
    return float(timeout)


def _remaining(deadline):
    seconds = deadline - time.monotonic()
    if seconds <= 0:
        raise TimeoutError
    return seconds


def _check_cancel(cancel_event):
    if cancel_event is not None and cancel_event.is_set():
        raise QueryCancelled("查询已取消。")


def _wait(signal, deadline, cancel_event):
    while True:
        _check_cancel(cancel_event)
        left = _remaining(deadline)
        if signal.is_set():
            return
        if signal.wait(left if cancel_event is None else min(left, _CANCEL_SLICE)):
            _check_cancel(cancel_event)
            _remaining(deadline)
            return


def _bounded(work, deadline, slots, cancel_event=None):
    # An OS resolver or TLS handshake cannot always be interrupted. Bound the
    # wait and concurrent workers; canceled clients never apply their late results.
    _check_cancel(cancel_event)
    _remaining(deadline)
    if not slots.acquire(blocking=False):
        raise QueryBusy("其他查询正在进行，请稍后重试。")
    complete = threading.Event()
    result = []

    def run():
        try:
            _check_cancel(cancel_event)
            _remaining(deadline)
            result.append((True, work()))
        except Exception as exc:
            result.append((False, exc))
        finally:
            slots.release()
            complete.set()

    try:
        threading.Thread(target=run, name="akuma-network", daemon=True).start()
    except RuntimeError:
        slots.release()
        raise ServerQueryError("无法启动网络查询。") from None
    _wait(complete, deadline, cancel_event)
    ok, value = result[0]
    if not ok:
        raise value
    return value


def _resolve(host, port, deadline, cancel_event=None):
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        def lookup():
            return socket.getaddrinfo(host, port, type=socket.SOCK_DGRAM,
                                      proto=socket.IPPROTO_UDP)

        rows = _bounded(lookup, deadline, _DNS_SLOTS, cancel_event)
        # Source servers generally listen on IPv4. Contact only one address,
        # and only the numeric peer already returned by the operating system.
        for family in (socket.AF_INET, socket.AF_INET6):
            for af, _, _, _, target in rows:
                if af == family and _unicast(ipaddress.ip_address(target[0])):
                    return af, target
        raise ServerQueryError("主机名未解析到可用的单播地址。")
    if ip.version == 4:
        return socket.AF_INET, (host, port)
    return socket.AF_INET6, (host, port, 0, 0)


def _recv(sock, deadline, cancel_event=None):
    while True:
        _check_cancel(cancel_event)
        left = _remaining(deadline)
        whole = cancel_event is None or left <= _CANCEL_SLICE
        sock.settimeout(left if whole else _CANCEL_SLICE)
        try:
            packet = sock.recv(65535)
        except TimeoutError:
            if whole:
                raise
            continue
        _check_cancel(cancel_event)
        _remaining(deadline)
        return packet


def _invalid():
    return ServerQueryError("服务器返回了无效或不受支持的 Source 查询数据。")


def _message(sock, deadline, cancel_event=None):
    packet = _recv(sock, deadline, cancel_event)
    received = time.perf_counter_ns()
    if packet.startswith(_SIMPLE):
        return packet[4:], received
    pieces = {}
    used = 0
    key = None
    expanded = checksum = None
    for _ in range(_MAX_PARTS * 3):
        if len(packet) < 12 or not packet.startswith(_SPLIT):
            raise _invalid()
        ident, total, index, split_size = struct.unpack_from("<IBBH", packet, 4)
        if not 1 <= total <= _MAX_PARTS or index >= total or not split_size:
            raise _invalid()
        this_key = (ident, total, split_size)
        if key is not None and this_key != key:
            raise _invalid()
        key = this_key
        compressed = bool(ident & 0x80000000)
        body = packet[12:]
        if compressed and index == 0:
            if len(body) < 8:
                raise _invalid()
            size, crc = struct.unpack_from("<II", body)
            if not 1 <= size <= _MAX_BYTES or (expanded is not None and
                                                 (size, crc) != (expanded, checksum)):
                raise _invalid()
            expanded, checksum, body = size, crc, body[8:]
        if not body or len(body) > split_size:
            raise _invalid()
        if index in pieces:
            if pieces[index] != body:
                raise _invalid()
        else:
            used += len(body)
            if used > _MAX_BYTES:
                raise _invalid()
            pieces[index] = body
        if len(pieces) == total:
            payload = b"".join(pieces[i] for i in range(total))
            if compressed:
                decoder = bz2.BZ2Decompressor()
                try:
                    payload = decoder.decompress(payload, max_length=expanded + 1)
                except (OSError, EOFError):
                    raise _invalid() from None
                if (not decoder.eof or decoder.unused_data or len(payload) != expanded or
                        zlib.crc32(payload) != checksum):
                    raise _invalid()
            # Modern Source responses can enclose the normal four-byte header.
            return payload.removeprefix(_SIMPLE), received
        packet = _recv(sock, deadline, cancel_event)
    raise _invalid()


class _Reader:
    def __init__(self, data):
        self.data = data
        self.offset = 0

    def read(self, length):
        end = self.offset + length
        if end > len(self.data):
            raise _invalid()
        value = self.data[self.offset:end]
        self.offset = end
        return value

    def number(self, length):
        return int.from_bytes(self.read(length), "little")

    def string(self, display_limit=256):
        end = self.data.find(b"\0", self.offset, self.offset + 8193)
        if end < 0:
            raise _invalid()
        text = self.data[self.offset:end].decode("utf-8", errors="replace")
        self.offset = end + 1
        # The name is supplied by the server; don't render control/bidi characters in the UI.
        return "".join(c for c in text if not unicodedata.category(c).startswith("C"))[:display_limit]


def _server_info(payload, host, port, latency_us):
    r = _Reader(payload)
    if r.read(1) != b"I":
        raise _invalid()
    r.read(1)  # Source protocol version
    name, map_name = r.string(), r.string()
    r.string()  # game folder
    r.string()  # display title
    app_id = r.number(2)
    players, capacity, bots = r.read(3)
    _, _, visibility, _ = r.read(4)  # type, OS, password flag, secure flag
    r.string()  # version
    flags = r.number(1) if r.offset < len(payload) else 0
    advertised_port = r.number(2) if flags & 0x80 else 0
    game_port = advertised_port or port
    port_source = "advertised" if advertised_port else "assumed_query_port"
    if flags & 0x10:
        r.read(8)  # Steam server ID
    if flags & 0x40:
        r.read(2)
        r.string()  # SourceTV name
    tags = r.string(1024) if flags & 0x20 else ""
    if flags & 0x01:
        full_id = r.number(8) & 0xFFFFFF
        if full_id:
            app_id = full_id
    if app_id != _APP:
        raise ServerQueryError("此地址未报告为《求生之路 2》服务器（AppID 550）。")
    return {"address": _endpoint(host, port), "name": name, "map": map_name,
            "players": players, "capacity": capacity, "bots": bots,
            "ping_us": latency_us, "ping_ms": (latency_us + 500) // 1000,
            "source": "a2s", "sample_kind": "direct", "received_at": time.time(),
            "reachable": True, "has_password": bool(visibility) if visibility in (0, 1) else None,
            "tags": tags, "app_id": app_id, "game_port": game_port,
            "connect_address": _endpoint(host, game_port), "connect_port_source": port_source}


def _measure_probe(host, port, deadline, cancel_event):
    try:
        _check_cancel(cancel_event)
        family, target = _resolve(host, port, deadline, cancel_event)
        _check_cancel(cancel_event)
        with socket.socket(family, socket.SOCK_DGRAM, socket.IPPROTO_UDP) as sock:
            sock.settimeout(_remaining(deadline))
            sock.connect(target)
            _check_cancel(cancel_event)
            # Windows perf_counter is high-resolution; DNS and queue wait are not RTT.
            start = time.perf_counter_ns()
            sock.send(_INFO)
            message, first = _message(sock, deadline, cancel_event)
            latency_us = max(0, (first - start + 500) // 1000)
            if message[:1] == b"A":
                if len(message) != 5:
                    raise _invalid()
                _check_cancel(cancel_event)
                sock.settimeout(_remaining(deadline))
                sock.send(_INFO + message[1:])
                message, _ = _message(sock, deadline, cancel_event)
            _check_cancel(cancel_event)
            row = _server_info(message, host, port, latency_us)
            _remaining(deadline)
            return row
    except TimeoutError:
        raise QueryTimeout("查询超时；请检查查询端口、网络或服务器状态。") from None
    except ServerQueryError:
        raise
    except (OSError, UnicodeError) as exc:
        raise ServerQueryError(f"无法查询服务器：{exc}") from exc


class _Probe:
    def __init__(self):
        self.done = threading.Event()
        self.stop = threading.Event()
        self.waiters = 0
        self.row = self.error = None


def _run_probe(flight, key, host, port, deadline):
    try:
        flight.row = _measure_probe(host, port, deadline, flight.stop)
    except Exception as exc:
        error_type = type(exc) if isinstance(exc, ServerQueryError) else ServerQueryError
        flight.error = (error_type, str(exc) or "查询失败。")
    finally:
        with _PROBE_LOCK:
            _probe_active.pop(key, None)
            if not flight.stop.is_set() and flight.waiters:
                _probe_recent[key] = (time.monotonic(), flight.row, flight.error)
                _probe_recent.move_to_end(key)
                while len(_probe_recent) > 128:
                    _probe_recent.popitem(last=False)
            flight.done.set()


def query_server(address: str, timeout: float = 2.0, *, cancel_event=None,
                 reuse_for: float = 1.0) -> dict:
    """On-demand direct status query; call from a UI worker, never the Tk thread.

    One UDP request, plus at most one valid challenge follow-up. Concurrent calls
    for one normalized endpoint share a probe; canceling one waiter does not
    cancel another. The first caller's timeout bounds the shared wire operation.
    For debounce, reuse successes and failures for up to reuse_for seconds (0–5).
    A reused row retains its original wall-clock received_at, RTT and field values.
    No background polling. Only a complete, valid L4D2 response produces a row.
    """
    _check_cancel(cancel_event)
    host, port = _parts(address)
    key = _endpoint(host, port)
    start = time.monotonic()
    deadline = start + _seconds(timeout)
    if (type(reuse_for) not in (int, float) or not 0 <= reuse_for <= 5):
        raise ValueError("复用时间须为 0 至 5 秒。")
    while True:
        with _PROBE_LOCK:
            _check_cancel(cancel_event)
            now = time.monotonic()
            if now >= deadline:
                raise QueryTimeout("等待同一地址的查询结束时超时。")
            flight = _probe_active.get(key)
            if flight is None or not flight.stop.is_set():
                shared = flight is not None
                if flight is None:
                    hit = _probe_recent.get(key)
                    if hit and 0 <= now - hit[0] < reuse_for:
                        if hit[2]:
                            cls, message = hit[2]
                            raise cls(message)
                        return {**hit[1], "sample_kind": "cached"}
                    if len(_probe_active) >= 4:
                        raise QueryBusy("正在查询的地址已达上限，请稍候。")
                    _probe_active[key] = flight = _Probe()
                flight.waiters += 1
                if not shared:
                    try:
                        threading.Thread(target=_run_probe, args=(flight, key, host, port, deadline),
                                         name="akuma-a2s", daemon=True).start()
                    except RuntimeError:
                        _probe_active.pop(key, None)
                        raise ServerQueryError("无法启动查询。") from None
                break
            # Its last waiter already left. Do not join stale work or open a
            # parallel socket. Wait outside the lock; other retries will then
            # share the newly registered probe (or its newly received sample).
            retiring = flight.done
        try:
            _wait(retiring, deadline, cancel_event)
        except TimeoutError:
            raise QueryTimeout("等待上一查询关闭时超时；未发出新的查询。") from None
    try:
        _wait(flight.done, deadline, cancel_event)
        if flight.error:
            cls, message = flight.error
            raise cls(message)
        return {**flight.row, "sample_kind": "shared" if shared else "direct"}
    except TimeoutError:
        raise QueryTimeout("查询超时；请检查查询端口、网络或服务器状态。") from None
    finally:
        with _PROBE_LOCK:
            flight.waiters -= 1
            if not flight.waiters and not flight.done.is_set():
                # A forced refresh was abandoned; its immediate retry must not
                # silently reuse an even older pre-cancellation measurement.
                _probe_recent.pop(key, None)
                flight.stop.set()


_RPG_MARK = re.compile(r"(?<![a-z0-9])(?:rpg|arpg|mmorpg|role[ -]?playing[ -]+game)(?![a-z0-9])|角色扮演")
_RPG_NEG_BEFORE = re.compile(r"(?:(?<![a-z0-9])(?:non|no|not|without|anti|disabled?)"
                             r"(?:[\s_-]+(?:a|an))?|非|无|無|不含|不是|禁用|关闭|關閉)[\s_:=-]*$")
_RPG_NEG_AFTER = re.compile(r"^[\s_:=-]*(?:off\b|false\b|disabled\b|free\b|0\b|关闭|關閉|禁用)")


def rpg_evidence(row: Mapping) -> str | None:
    """Return the source of an explicit positive marker, or None (not proof of vanilla).

    Look only at name and tags, not map, prefix, capacity, region or themed words.
    Conflicting or explicitly negative labels are conservatively unclassified.
    """
    evidence = None
    for field, label in (("tags", "服务器标签"), ("name", "房间名")):
        value = row.get(field)
        if not isinstance(value, str):
            continue
        value = unicodedata.normalize("NFKC", value[:2048]).casefold()
        for marker in _RPG_MARK.finditer(value):
            before, after = value[max(0, marker.start() - 30):marker.start()], value[marker.end():]
            if _RPG_NEG_BEFORE.search(before) or _RPG_NEG_AFTER.match(after):
                return None
            if evidence is None:
                evidence = label + "明确标注 RPG／角色扮演"
    return evidence


def _available(row, now):
    src = row.get("source")
    if src not in ("a2s", "srcdslist") or row.get("query_state", "ready") != "ready":
        return False
    if row.get("reachable") is not True or row.get("has_password") is not False:
        return False
    received = row.get("received_at")
    if type(received) not in (int, float) or not 0 <= now - received <= (120 if src == "a2s" else 360):
        return False
    players, capacity = row.get("players"), row.get("capacity")
    return type(players) is int and type(capacity) is int and 0 <= players < capacity <= 255


def filter_servers(rows: Iterable[Mapping], min_players: int = 0,
                   max_players: int | None = None, exclude_keywords: Iterable[str] = (),
                   *, hide_full: bool = False, available_only: bool = False,
                   rpg_mode: str = "any") -> list[dict]:
    """Filter copies in input order. Counts/tags are server reports, not proof of mods.

    Unknown counts stay visible unless a nontrivial count/fullness filter is active.
    A single string is one keyword; an iterable can contain several. Availability
    is a recent, ready, reachable, non-passworded report with a free slot; it is
    not a guarantee of admission. RPG filtering uses affirmative public labels.
    """
    if (type(min_players) is not int or min_players < 0 or
            (max_players is not None and
             (type(max_players) is not int or max_players < min_players))):
        raise ValueError("人数上限不能小于下限，人数须为非负整数。")
    if rpg_mode not in ("any", "exclude", "only"):
        raise ValueError("RPG 筛选须为 any、exclude 或 only。")
    now = time.time() if available_only else 0
    words = [exclude_keywords] if isinstance(exclude_keywords, str) else list(exclude_keywords)
    if not all(isinstance(word, str) for word in words):
        raise ValueError("排除词须为文本。")
    needles = [word.strip().casefold() for word in words if word.strip()]
    result = []
    for row in rows:
        if available_only and not _available(row, now):
            continue
        if rpg_mode != "any" and (rpg_evidence(row) is not None) != (rpg_mode == "only"):
            continue
        players, capacity = row.get("players"), row.get("capacity")
        if min_players or max_players is not None or hide_full:
            if type(players) is not int or players < min_players:
                continue
            if max_players is not None and players > max_players:
                continue
            if hide_full and (type(capacity) is not int or players >= capacity):
                continue
        if needles:
            fields = (str(row.get(key) or "").casefold() for key in ("name", "map", "tags"))
            if any(word in field for field in fields for word in needles):
                continue
        result.append(dict(row))
    return result


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _open_json(url, seconds, label):
    # urllib respects the user's normal system proxy. Do not add a cookie jar,
    # share authentication, or follow a redirect to a new URL.
    req = Request(url, headers={"Accept": "application/json", "Accept-Encoding": "identity",
                                "User-Agent": "Akuma-Max/1"})
    try:
        return build_opener(_NoRedirect()).open(req, timeout=seconds)
    except HTTPError as exc:
        code = exc.code
        exc.close()
        if code == 429:
            raise ServerQueryError(f"{label}请求过于频繁（429），请一分钟后重试。") from None
        raise ServerQueryError(f"{label}返回 HTTP {code}；也可以手动添加地址。") from None


def _directory_get(ip, seconds, *, details=False, cancel_event=None):
    _check_cancel(cancel_event)
    query = urlencode({"addr": str(ip), "format": "json"})
    url = "https://api.steampowered.com/ISteamApps/GetServersAtAddress/v1/?" + query
    with _open_json(url, seconds, "Steam 目录") as response:
        if response.status != 200:
            raise ServerQueryError(f"Steam 目录返回 HTTP {response.status}。")
        _check_cancel(cancel_event)
        raw = response.read(_MAX_BYTES + 1)
        _check_cancel(cancel_event)
    stamp = time.time()
    if len(raw) > _MAX_BYTES:
        raise ServerQueryError("Steam 目录响应过大。")
    try:
        data = json.loads(raw.decode("utf-8"))
        result = data["response"]
        if not isinstance(result, dict) or result.get("success") is not True:
            raise ValueError
        records = result.get("servers", [])
        if not isinstance(records, list):
            raise ValueError
    except (KeyError, TypeError, ValueError, RecursionError):
        raise ServerQueryError("无法解析 Steam 目录响应；可直接添加服务器地址。") from None
    found = {}
    for row in records:
        _check_cancel(cancel_event)
        if not isinstance(row, dict) or str(row.get("appid")) != str(_APP):
            continue
        addr = row.get("addr")
        if not isinstance(addr, str) or addr.count(":") != 1:
            continue
        try:
            host, port = _parts(addr)
        except ValueError:
            continue
        if host == str(ip):
            endpoint = _endpoint(host, port)
            raw_game_port = row.get("gameport")
            if type(raw_game_port) is int:
                advertised = raw_game_port
            elif isinstance(raw_game_port, str) and re.fullmatch(r"[0-9]{1,5}", raw_game_port):
                advertised = int(raw_game_port)
            else:
                advertised = 0
            known = 1 <= advertised <= 65535
            game_port = advertised if known else port
            detail = {"address": endpoint, "connect_address": _endpoint(host, game_port),
                      "connect_port_source": "steam_directory" if known else "assumed_query_port",
                      "game_port": game_port, "app_id": _APP, "source": "steam_directory",
                      "name": "", "map": "", "tags": "", "players": None,
                      "capacity": None, "bots": None, "ping_ms": None, "ping_us": None,
                      "received_at": stamp, "sample_kind": "directory",
                      "reachable": None, "has_password": None}
            if endpoint not in found or (known and
                                        found[endpoint]["connect_port_source"] == "assumed_query_port"):
                found[endpoint] = detail
            if len(found) == 32:
                break
    return list(found.values()) if details else list(found)


def normalize_public_ipv4(ip: str) -> str:
    """Pure, exact validation for a user-specified keyless Steam directory lookup."""
    try:
        if not isinstance(ip, str):
            raise ValueError
        address = _public_ip(ip.strip())
        if address.version != 4 or ":" in ip:
            raise ValueError
        return str(address)
    except ValueError:
        raise ValueError("目录只接受单个公网 IPv4（不含端口）；局域网地址请直接添加。") from None


def _steam_lookup(ip, timeout, *, details, cancel_event=None):
    global _next_directory
    _check_cancel(cancel_event)
    seconds = _seconds(timeout)
    address = normalize_public_ipv4(ip)
    now = time.monotonic()
    with _DIRECTORY_LOCK:
        if now < _next_directory:
            raise ServerQueryError("目录请求过于频繁，请稍候 5 秒。")
        _next_directory = now + 5.0
    try:
        return _bounded(lambda: _directory_get(address, seconds, details=details, cancel_event=cancel_event),
                        now + seconds, _DIRECTORY_SLOT, cancel_event)
    except TimeoutError:
        raise QueryTimeout("Steam 目录查询超时；可直接添加服务器地址。") from None
    except ServerQueryError:
        raise
    except (OSError, http.client.HTTPException) as exc:
        raise ServerQueryError(f"无法联系 Steam 目录：{exc}") from exc


def discover_servers(ip: str, timeout: float = 4.0, *, cancel_event=None) -> list[str]:
    """Explicit Steam lookup of at most 32 query addresses on one public IPv4.

    Sends the entered IP to Valve, not names or favorites. No game servers are
    contacted. The shared rate limit is one Steam directory lookup per 5 seconds.
    """
    return _steam_lookup(ip, timeout, details=False, cancel_event=cancel_event)


def discover_server_rows(ip: str, timeout: float = 4.0, *, cancel_event=None) -> list[dict]:
    """Same Steam directory lookup, retaining the advertised game port when available."""
    return _steam_lookup(ip, timeout, details=True, cancel_event=cancel_event)


def _array_items(response, cancel_event=None):
    """Read complete items of a JSON array without loading a large global list."""
    decoder = json.JSONDecoder()
    utf8 = codecs.getincrementaldecoder("utf-8")()
    buf = ""
    total = 0
    eof = False

    def pull():
        nonlocal buf, total, eof
        _check_cancel(cancel_event)
        block = response.read(16 * 1024)
        _check_cancel(cancel_event)
        total += len(block)
        if total > 2 * 1024 * 1024:
            raise ValueError("directory size limit")
        eof = not block
        buf += utf8.decode(block, final=eof)

    def skip_space():
        nonlocal buf
        buf = buf.lstrip()
        while not buf and not eof:
            pull()
            buf = buf.lstrip()

    skip_space()
    if not buf.startswith("["):
        raise ValueError("not an array")
    buf = buf[1:]
    skip_space()
    if buf.startswith("]"):
        return
    for _ in range(1024):
        _check_cancel(cancel_event)
        while True:
            try:
                row, end = decoder.raw_decode(buf)
            except json.JSONDecodeError:
                if eof or len(buf) > 32768:
                    raise ValueError("invalid or oversized directory row") from None
                pull()
            else:
                if end > 32768:
                    raise ValueError("oversized directory row")
                break
        buf = buf[end:]
        skip_space()
        separator = buf[:1]
        if separator not in (",", "]"):
            raise ValueError("invalid directory separator")
        yield row
        if separator == "]":
            return
        buf = buf[1:]
        skip_space()


def _public_ip(value):
    if not isinstance(value, str) or "%" in value:
        raise ValueError
    ip = ipaddress.ip_address(value)
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    if (not ip.is_global or not _unicast(ip) or ip.is_reserved or ip.is_link_local or
            ip.is_loopback or ip.is_private):
        raise ValueError
    # These special-use IPv4 blocks weren't consistently tagged in Python 3.11/3.12.
    if ip.version == 4 and (ip in ipaddress.IPv4Network("192.0.0.0/24") or
                            ip in ipaddress.IPv4Network("192.88.99.0/24")):
        raise ValueError
    return ip


def _community_row(record, mode):
    if (not isinstance(record, dict) or record.get("reachable") is not True or
            record.get("steam_relay") is True):
        return None
    try:
        ip = _public_ip(record.get("ip"))
        port = str(record.get("port"))
        if not re.fullmatch(r"[0-9]{1,5}", port) or not 1 <= int(port) <= 65535:
            return None
    except ValueError:
        return None
    players, capacity = record.get("players"), record.get("max_players")
    if (type(players) is not int or not 0 <= players <= 255 or
            type(capacity) is not int or not 1 <= capacity <= 255):
        return None

    def field(name, limit):
        text = record.get(name)
        if not isinstance(text, str):
            return ""
        return "".join(c for c in text[:limit * 3]
                       if not unicodedata.category(c).startswith("C"))[:limit]

    addr = _endpoint(str(ip), int(port))
    bots = record.get("bots")
    return {"address": addr, "connect_address": addr, "name": field("name", 256),
            "map": field("map_name", 256), "tags": field("gametype", 1024),
            "players": players, "capacity": capacity, "ping_ms": None, "ping_us": None,
            "reachable": True, "has_password": record["has_password"]
            if type(record.get("has_password")) is bool else None,
            "bots": bots if type(bots) is int and 0 <= bots <= 255 else None,
            "source": "srcdslist", "mode": mode, "app_id": _APP, "game_port": int(port),
            "connect_port_source": "community_directory"}


def _community_get(mode, seconds, cancel_event=None):
    # mode is one of our fixed provider slugs. No favorite, name, login or arbitrary
    # address is submitted; the directory can see the normal requester's IP address.
    _check_cancel(cancel_event)
    url = f"https://srcdslist.com/api/v1/quickplay/{mode}/servers?game=l4d2"
    found = {}
    with _open_json(url, seconds, "社区目录 srcdslist") as response:
        if response.status != 200:
            raise ServerQueryError(f"社区目录 srcdslist 返回 HTTP {response.status}。")
        try:
            for item in _array_items(response, cancel_event):
                row = _community_row(item, mode)
                if row is not None:
                    found.setdefault(row["address"], row)
                    if len(found) >= 128:
                        break
        except (ValueError, UnicodeError, RecursionError):
            raise ServerQueryError("无法读取社区目录数据；可改用 Steam 目录或手动地址。") from None
    stamp = time.time()
    return [{**row, "received_at": stamp, "sample_kind": "directory"} for row in found.values()]


def community_servers(mode: str = "coop", timeout: float = 6.0, *, cancel_event=None) -> list[dict]:
    """Fetch up to 128 entries of one L4D2 mode from the independent srcdslist catalog.

    Explicit UI action, not Valve matchmaking. Upstream is about five minutes old;
    'players' is the provider's active-person count. No individual server is
    pinged, so 'ping_ms' is None. Replies may be empty, incomplete or stale.
    Reuse a mode for 60 seconds and make at most one HTTPS call per 5 seconds.
    """
    global _next_community
    _check_cancel(cancel_event)
    if not isinstance(mode, str):
        raise ValueError("未知社区目录模式。")
    slug = mode.strip().lower()
    if slug == "coop":
        slug = "campaign"
    if slug not in COMMUNITY_MODES:
        raise ValueError("未知社区目录模式。")
    seconds = _seconds(timeout)
    now = time.monotonic()
    with _COMMUNITY_LOCK:
        cached = _community_cache.get(slug)
        if cached is not None and now - cached[0] < 60:
            return [{**row, "sample_kind": "cached"} for row in cached[1]]
        if now < _next_community:
            raise ServerQueryError("社区目录请求过于频繁，请稍候 5 秒。")
        _next_community = now + 5.0
    try:
        rows = _bounded(lambda: _community_get(slug, seconds, cancel_event),
                        now + seconds, _COMMUNITY_SLOT, cancel_event)
    except TimeoutError:
        raise QueryTimeout("社区目录超时；可改用 Steam 目录或手动地址。") from None
    except ServerQueryError:
        raise
    except (OSError, http.client.HTTPException) as exc:
        raise ServerQueryError(f"无法联系社区目录 srcdslist：{exc}") from exc
    _check_cancel(cancel_event)
    with _COMMUNITY_LOCK:
        _community_cache[slug] = (time.monotonic(), rows)
    return [dict(row) for row in rows]
