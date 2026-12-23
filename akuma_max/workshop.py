"""Read L4D2 Workshop metadata and compose links to Steam. Never downloads or subscribes.

Sources: https://partner.steamgames.com/doc/webapi/ISteamRemoteStorage
         https://partner.steamgames.com/doc/webapi/IPublishedFileService#QueryFiles
         https://partner.steamgames.com/doc/webapi_overview/auth
         https://partner.steamgames.com/doc/features/workshop/implementation
"""
from __future__ import annotations

import json
import os
import re
import unicodedata
from http.client import HTTPException
from threading import BoundedSemaphore, Event, Thread
from time import monotonic
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

APP_ID = 550
KEY_ENV = "STEAM_WEB_API_KEY"
_API = "https://api.steampowered.com"
_DETAILS = _API + "/ISteamRemoteStorage/GetPublishedFileDetails/v1/"
_COLLECTION = _API + "/ISteamRemoteStorage/GetCollectionDetails/v1/"
_SEARCH = _API + "/IPublishedFileService/QueryFiles/v1/"
_WEB = "https://steamcommunity.com"
_BATCH = 25
_MAX_CHILDREN = 1000
_SEARCH_LIMIT = 30
_MAX_BYTES = 4 * 1024 * 1024
# A socket timeout alone does not bound DNS resolution or waiting for all headers.
# Never queue more work behind stuck system calls. Only the actual worker releases its lane.
_NETWORK_SLOTS = BoundedSemaphore(2)
_REQUEST_LIMIT = 10.0
_TIMEOUT = "连接 Steam 超时。请检查网络后重试，或稍后打开官方网站。"
_BUSY = "仍有 Steam 网络请求等待系统响应。请稍后重试；网页入口和离线功能不受影响。"
_MAX_U64 = (1 << 64) - 1
_HIDDEN = {9, 15, 42}  # FileNotFound, AccessDenied, NoMatch


class WorkshopError(Exception):
    """A user-facing failure, safe to display without printing a request or key."""


class WorkshopInputError(WorkshopError, ValueError):
    """Rejected user input; no request was made."""


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        # No public API route used here needs a redirect. Never forward a key.
        return None


def _digits(value: object) -> str | None:
    if type(value) is int:
        return str(value) if 0 < value <= _MAX_U64 else None
    if isinstance(value, str) and re.fullmatch(r"[0-9]{1,20}", value):
        n = int(value)
        if 0 < n <= _MAX_U64:
            return str(n)
    return None


def normalize_item_id(item_id: str) -> str:
    """Accept a decimal ID, official HTTPS details link, or Steam client page link."""
    invalid = "请输入有效的创意工坊数字 ID，或 Steam 官方项目链接。"
    if not isinstance(item_id, str) or len(item_id) > 2048:
        raise WorkshopInputError(invalid)
    value = item_id.strip()
    if not value or any(unicodedata.category(c) in ("Cc", "Cs") for c in value):
        raise WorkshopInputError(invalid)
    parsed = _digits(value)
    if not parsed:
        try:
            parts = urlsplit(value)
            path = parts.path.rstrip("/")
            if (parts.scheme == "https" and parts.netloc.lower() == "steamcommunity.com"
                    and path in ("/sharedfiles/filedetails", "/workshop/filedetails")):
                ids = parse_qs(parts.query, keep_blank_values=True, max_num_fields=64).get("id", [])
                parsed = _digits(ids[0]) if len(ids) == 1 else None
            elif (parts.scheme == "steam" and parts.netloc.lower() == "url"
                  and path.startswith("/CommunityFilePage/") and not parts.query):
                parsed = _digits(path.removeprefix("/CommunityFilePage/"))
        except ValueError:
            pass
    if not parsed:
        raise WorkshopInputError(invalid)
    return parsed


def item_url(item_id: str) -> str:
    return _WEB + "/sharedfiles/filedetails/?id=" + normalize_item_id(item_id)


def steam_client_url(item_id: str) -> str:
    """Navigation only. Steam must handle steam://; the user chooses whether to subscribe."""
    return "steam://url/CommunityFilePage/" + normalize_item_id(item_id)


def _query_text(query: str) -> str:
    if not isinstance(query, str):
        raise WorkshopInputError("搜索词必须是文字。")
    query = query.strip()
    if len(query) > 256 or any(unicodedata.category(c) in ("Cc", "Cs") for c in query):
        raise WorkshopInputError("搜索词最多 256 个字符，且不能包含控制字符。")
    return query


def browse_url(query: str = "", collections: bool = False) -> str:
    """Official website search. This does not need an account or Web API key."""
    query = _query_text(query)
    params = {"appid": str(APP_ID), "section": "collections" if collections else "readytouseitems"}
    if query:
        params.update(searchtext=query, browsesort="textsearch")
    return _WEB + "/workshop/browse/?" + urlencode(params)


def _bad_reply() -> WorkshopError:
    return WorkshopError("Steam 返回的数据不完整或格式不符。请稍后重试，或打开工坊网页。")


def _request(url: str, params: dict, deadline: float, key: str | None = None) -> dict:
    """Bound caller wait across DNS, proxy, TLS, headers and body, even if the OS stalls.

    A timed-out OS call may finish later. At most two such calls exist, they are
    daemons, and no further lookup is queued when both lanes are occupied.
    """
    until = min(deadline, monotonic() + _REQUEST_LIMIT)
    if until <= monotonic():
        raise WorkshopError(_TIMEOUT)
    slots = _NETWORK_SLOTS
    if not slots.acquire(blocking=False):
        raise WorkshopError(_BUSY)
    done, cancelled = Event(), Event()
    replies: list[dict] = []
    errors: list[str] = []

    def fetch() -> None:
        try:
            if not cancelled.is_set():
                reply = _read_response(url, params, until, key, cancelled)
                if not cancelled.is_set():
                    replies.append(reply)
        except WorkshopError as exc:
            errors.append(str(exc))
        except Exception:
            # Avoid exposing a request, its header, or a proxy diagnostic in the UI.
            errors.append("无法读取 Steam 响应，请稍后重试或使用网页。")
        finally:
            slots.release()
            done.set()

    try:
        Thread(target=fetch, name="SteamWorkshopHTTP", daemon=True).start()
    except (RuntimeError, OSError):
        slots.release()
        raise WorkshopError("无法启动 Steam 网络查询，请稍后重试。") from None
    try:
        if not done.wait(max(0.0, until - monotonic())):
            raise WorkshopError(_TIMEOUT)
    finally:
        cancelled.set()
    if errors:
        raise WorkshopError(errors[0])
    if not replies:
        raise WorkshopError(_TIMEOUT)
    return replies[0]


def _read_response(url: str, params: dict, deadline: float, key: str | None, cancelled: Event) -> dict:
    params = urlencode(params).encode("ascii")
    if url == _SEARCH:
        req = Request(url + "?" + params.decode("ascii"), method="GET")
    else:
        req = Request(url, data=params, method="POST")
        req.add_header("Content-Type", "application/x-www-form-urlencoded")
    req.add_header("Accept", "application/json")
    req.add_header("User-Agent", "AkumaIndependent/1.0 (Workshop metadata)")
    if key is not None:
        req.add_unredirected_header("X-WebAPI-Key", key)

    remaining = deadline - monotonic()
    if remaining <= 0 or cancelled.is_set():
        raise WorkshopError(_TIMEOUT)
    try:
        with build_opener(_NoRedirect()).open(req, timeout=min(8.0, remaining)) as response:
            data = bytearray()
            while True:
                if cancelled.is_set() or monotonic() >= deadline:
                    raise WorkshopError(_TIMEOUT)
                # read1 performs at most one buffered socket read per iteration.
                block = response.read1(64 * 1024)
                if not block:
                    break
                data.extend(block)
                if len(data) > _MAX_BYTES:
                    raise WorkshopError("Steam 的响应过大，未加载。请在官方工坊网页中查看。")
    except HTTPError as exc:
        status = exc.code
        exc.close()
        if status == 429:
            raise WorkshopError("Steam 请求过于频繁，请稍后重试。") from None
        if status in (401, 403) and key is not None:
            raise WorkshopError("Steam 拒绝了个人 Web API 密钥。请检查配置，或改用网页搜索。") from None
        raise WorkshopError(f"Steam 请求失败（HTTP {status}）。可稍后重试或使用网页。") from None
    except TimeoutError:
        raise WorkshopError(_TIMEOUT) from None
    except (URLError, OSError, HTTPException):
        raise WorkshopError("未能连接 Steam。请检查网络，或稍后再试。") from None
    try:
        root = json.loads(data.decode("utf-8"))
    except (ValueError, UnicodeError, RecursionError):
        raise _bad_reply() from None
    response = root.get("response") if isinstance(root, dict) else None
    if not isinstance(response, dict):
        raise _bad_reply()
    if "result" in response:
        _check_status(response)
    return response


def _as_number(value: object) -> int | None:
    if type(value) is int:
        return value
    if isinstance(value, str) and re.fullmatch(r"[0-9]{1,10}", value):
        return int(value)
    return None


def _check_status(row: dict, *, allow_hidden: bool = False) -> bool:
    n = _as_number(row.get("result"))
    if n == 1:
        return True
    if n is None:
        raise _bad_reply()
    if allow_hidden and n in _HIDDEN:
        return False
    if n in _HIDDEN:
        raise WorkshopError(f"Steam 未提供该项目或合集（返回码 {n}）。请确认编号和可见性。")
    raise WorkshopError(f"Steam 未完成查询（返回码 {n}）。请稍后重试。")


def _rows(response: dict, field: str) -> list[dict]:
    rows = response.get(field)
    if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
        raise _bad_reply()
    return rows


def _details(ids: list[str], deadline: float, *, strict: bool = False) -> list[dict]:
    """Hydrate only requested IDs, in request order; never use a URL from the response."""
    result = []
    for start in range(0, len(ids), _BATCH):
        group = ids[start:start + _BATCH]
        form = {f"publishedfileids[{i}]": ident for i, ident in enumerate(group)}
        form["itemcount"] = str(len(group))
        reply = _request(_DETAILS, form, deadline)
        rows = _rows(reply, "publishedfiledetails")
        by_id = {}
        for row in rows:
            ident = _digits(row.get("publishedfileid"))
            if ident not in group or ident in by_id:
                raise _bad_reply()
            by_id[ident] = row
        for ident in group:
            row = by_id.get(ident)
            if row is None:
                raise _bad_reply()
            if not _check_status(row, allow_hidden=not strict):
                continue
            app = _as_number(row.get("consumer_app_id"))
            if app is None:
                raise _bad_reply()
            if app != APP_ID:
                if strict:
                    raise WorkshopError(f"此项目的 App ID 是 {app}，不属于求生之路 2（550）。")
                continue
            if "visibility" in row and _as_number(row["visibility"]) not in (0, 3):
                if strict:
                    raise WorkshopError("此项目不是公开或可通过链接查看的工坊项目。")
                continue
            title = row.get("title")
            if not isinstance(title, str):
                raise _bad_reply()
            title = "".join(c if unicodedata.category(c) not in ("Cc", "Cs") else " " for c in title)
            title = " ".join(title.split())[:256] or f"Steam 项目 {ident}"
            result.append({"id": ident, "title": title, "app_id": app, "url": item_url(ident)})
    return result


def get_item(item_id: str) -> dict:
    """Return one L4D2 entry: id (str), title (str), app_id (int), official url (str)."""
    return _details([normalize_item_id(item_id)], monotonic() + 12, strict=True)[0]


def get_collection(item_id: str) -> list[dict]:
    """Resolve up to 1000 immediate members, preserving collection order.

    Nested collections are links, not recursively expanded. Deleted, inaccessible or
    other-app members are omitted; a transport or malformed-reply failure is not an empty list.
    """
    ident = normalize_item_id(item_id)
    deadline = monotonic() + 90
    _details([ident], deadline, strict=True)  # verify that the parent consumes app 550
    reply = _request(_COLLECTION, {"collectioncount": 1, "publishedfileids[0]": ident}, deadline)
    rows = _rows(reply, "collectiondetails")
    if len(rows) != 1 or _digits(rows[0].get("publishedfileid")) != ident:
        raise _bad_reply()
    parent = rows[0]
    if not _check_status(parent, allow_hidden=True):
        raise WorkshopError("这个编号不是可读取的公开合集。请确认使用的是合集而非单个项目的编号。")
    children = _rows(parent, "children") if "children" in parent else []
    if len(children) > _MAX_CHILDREN:
        raise WorkshopError(f"本工具一次最多展开 {_MAX_CHILDREN} 个直接成员，请在 Steam 网页查看完整合集。")
    members = {}
    for pos, child in enumerate(children):
        member = _digits(child.get("publishedfileid"))
        if not member:
            raise _bad_reply()
        rank = _as_number(child.get("sortorder"))
        if member != ident:
            members.setdefault(member, rank if rank is not None else pos)
    return _details(sorted(members, key=members.get), deadline)


def search_items(query: str, collections: bool = False) -> list[dict]:
    """First page (up to 30); requires the user's own Steam Web API user key in KEY_ENV.

    No saved keys or publisher credentials. Only QueryFiles receives the key, over TLS
    in a non-redirected header; the public details requests intentionally receive none.
    """
    query = _query_text(query)
    key = os.environ.get(KEY_ENV, "").strip()
    if not key:
        raise WorkshopError(f"应用内搜索需要你自己的 Steam Web API 用户密钥（环境变量 {KEY_ENV}）。网页搜索免密钥。")
    if not re.fullmatch(r"[!-~]{1,128}", key):
        raise WorkshopError("个人 Web API 密钥格式无效。请检查配置，或改用网页搜索。")
    options = {"query_type": 12 if query else 0, "page": 1, "cursor": "*",
               "numperpage": _SEARCH_LIMIT, "appid": APP_ID, "filetype": 1 if collections else 0,
               "search_text": query, "ids_only": True}
    deadline = monotonic() + 25
    reply = _request(_SEARCH, {"input_json": json.dumps(options, ensure_ascii=False)}, deadline, key=key)
    if "publishedfiledetails" not in reply and _as_number(reply.get("total")) == 0:
        return []
    rows = _rows(reply, "publishedfiledetails")
    if len(rows) > _SEARCH_LIMIT:
        raise _bad_reply()
    ids = []
    for row in rows:
        if "result" in row and not _check_status(row, allow_hidden=True):
            continue
        ident = _digits(row.get("publishedfileid"))
        if not ident:
            raise _bad_reply()
        if ident not in ids:
            ids.append(ident)
    return _details(ids, deadline)
