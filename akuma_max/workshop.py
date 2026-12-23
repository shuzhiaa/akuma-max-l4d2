"""Read L4D2 Workshop metadata and compose links to Steam. Never downloads or subscribes.

Sources: https://partner.steamgames.com/doc/webapi/ISteamRemoteStorage
         https://partner.steamgames.com/doc/webapi/IPublishedFileService#QueryFiles
         https://partner.steamgames.com/doc/webapi_overview/auth
         https://partner.steamgames.com/doc/features/workshop/implementation
         https://steamcommunity.com/workshop/browse/?appid=550&l=english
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
# Snapshot of the selectable facets on Valve's L4D2 item browse page (2026-12-23):
# https://steamcommunity.com/workshop/browse/?appid=550&l=english
# Chinese captions are local UI text. Group headings are navigation, not implicit
# requirements: choosing Shotgun does not add the separate Game Content -> Weapons tag.
_FACET_TABLE = (
    ("Survivors", "幸存者", (
        ("Survivors", "幸存者"), ("Bill", "比尔"), ("Francis", "弗朗西斯"), ("Louis", "路易斯"),
        ("Zoey", "佐伊"), ("Coach", "教练"), ("Ellis", "埃利斯"), ("Nick", "尼克"),
        ("Rochelle", "罗谢尔"),
    )),
    ("Infected", "感染者", (
        ("Common Infected", "普通感染者"), ("Special Infected", "特殊感染者"), ("Boomer", "呕吐者"),
        ("Charger", "冲锋者"), ("Hunter", "猎人"), ("Jockey", "骑师"), ("Smoker", "烟鬼"),
        ("Spitter", "喷吐者"), ("Tank", "坦克"), ("Witch", "女巫"),
    )),
    ("Game Content", "游戏内容", (
        ("Campaigns", "战役"), ("Weapons", "武器"), ("Items", "物品"), ("Sounds", "声音"),
        ("Scripts", "脚本"), ("UI", "界面"), ("Miscellaneous", "杂项"), ("Models", "模型"),
        ("Textures", "贴图"),
    )),
    ("Game Modes", "游戏模式", (
        ("Single Player", "单人游戏"), ("Co-op", "合作模式"), ("Versus", "对抗模式"),
        ("Scavenge", "清道夫模式"), ("Survival", "生存模式"), ("Realism", "写实模式"),
        ("Realism Versus", "写实对抗"), ("Mutations", "突变模式"),
    )),
    ("Weapons", "武器", (
        ("Grenade Launcher", "榴弹发射器"), ("M60", "M60 机枪"), ("Melee", "近战武器"),
        ("Pistol", "手枪"), ("Rifle", "步枪"), ("Shotgun", "霰弹枪"), ("SMG", "冲锋枪"),
        ("Sniper", "狙击步枪"), ("Throwable", "投掷物"),
    )),
    ("Items", "物品", (
        ("Adrenaline", "肾上腺素"), ("Defibrillator", "除颤器"), ("Medkit", "急救包"),
        ("Pills", "止痛药"), ("Other", "其他"),
    )),
)
STEAM_TAG_GROUPS = {
    group: tuple(leaf for leaf, _ in entries) for group, _, entries in _FACET_TABLE
}
STEAM_GROUP_LABELS = {group: caption for group, caption, _ in _FACET_TABLE}
STEAM_TAGS = {leaf: label for _, _, entries in _FACET_TABLE for leaf, label in entries}
_VALID_TAGS = frozenset(STEAM_TAGS)
SORTS = {"default": "默认（关键词相关度／本周热门）", "recent": "最新发布",
         "updated": "最近更新", "subscribers": "累计订阅人数"}
_SORT_ARGS = {"recent": ("mostrecent", 1), "updated": ("lastupdated", 21),
              "subscribers": ("totaluniquesubscribers", 9)}
_ZH_CN = 6  # official Steam Community page with l=schinese reports ELanguage 6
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


def chinese_item_url(item_id: str) -> str:
    """Request the official Chinese page; Steam may still show the author's original text."""
    return item_url(item_id) + "&l=schinese"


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


def _filters(collections: bool, tag: str, tags: list[str] | tuple[str, ...],
             sort: str) -> tuple[str, ...]:
    """Validate the UI's explicit leaves once for both the web and native requests."""
    if not isinstance(sort, str) or sort not in SORTS:
        raise WorkshopInputError("请选择受支持的 Steam 排序。")
    if not isinstance(tag, str) or not isinstance(tags, (list, tuple)):
        raise WorkshopInputError("单标签请用 tag，多标签请用 tags 列表或元组。")
    if tag and tags:
        raise WorkshopInputError("不能同时指定 tag 和 tags。")
    chosen = (tag,) if tag else tags
    if collections and chosen:
        raise WorkshopInputError("合集搜索不按其中成员的标签筛选，请先清空项目标签。")
    if len(chosen) > 256:
        raise WorkshopInputError("一次最多接收 256 个标签值（包含重复项），请重新选择。")
    unique: dict[str, None] = {}
    for leaf in chosen:
        if not isinstance(leaf, str) or leaf not in _VALID_TAGS:
            raise WorkshopInputError("请选择列表中的 Steam 官方标签；分组标题或中文译名不能代替英文标签值。")
        unique[leaf] = None
    return tuple(unique)


def browse_url(query: str = "", collections: bool = False, *, tag: str = "",
               tags: list[str] | tuple[str, ...] = (), sort: str = "default") -> str:
    """Build an official website search. No key. An empty selection means no tag filter."""
    query = _query_text(query)
    selected = _filters(collections, tag, tags, sort)
    params: dict[str, str | tuple[str, ...]] = {
        "appid": str(APP_ID), "section": "collections" if collections else "readytouseitems", "l": "schinese",
    }
    if query:
        params["searchtext"] = query
    if sort != "default":
        params["browsesort"] = _SORT_ARGS[sort][0]
    elif query:
        params["browsesort"] = "textsearch"
    if selected:
        params["requiredtags[]"] = selected
    return _WEB + "/workshop/browse/?" + urlencode(params, doseq=True)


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


def _public_text(value: object) -> str:
    """Keep Steam wording, paragraphs, punctuation and BBCode; no markup is executed."""
    if value is None:
        return ""
    if not isinstance(value, str):
        raise _bad_reply()
    # Do not present nonprintable control bytes or isolated surrogate code points to Tk.
    return "".join(c if c in "\n\r\t" or unicodedata.category(c) not in ("Cc", "Cs") else " " for c in value)


def _tags(row: dict) -> list[str]:
    raw = row.get("tags", [])
    if not isinstance(raw, list):
        raise _bad_reply()
    found = {}
    for entry in raw:
        if isinstance(entry, dict) and isinstance(entry.get("tag"), str):
            value = _public_text(entry["tag"])
            if value and len(value) <= 256:
                found[value] = None
    return list(found)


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
            # 0 = publicly listed; 3 = unlisted/link-only. Missing is unknown, not public.
            visibility = _as_number(row.get("visibility"))
            if "visibility" in row and visibility not in (0, 3):
                if strict:
                    raise WorkshopError("此项目不是公开或可通过链接查看的工坊项目。")
                continue
            title = row.get("title")
            if not isinstance(title, str):
                raise _bad_reply()
            original = _public_text(title)
            label = " ".join(original.split())[:256] or f"Steam 项目 {ident}"
            description = _public_text(row.get("description"))
            result.append({"id": ident, "title": label, "original_title": original,
                           "description": description, "app_id": app, "url": item_url(ident),
                           "visibility": visibility,
                           "tags": _tags(row), "steam_title_zh": "", "steam_description_zh": ""})
    return result


def get_item(item_id: str) -> dict:
    """Return the anonymous Steam record, including original wording and actual returned tags."""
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


def search_items(query: str, collections: bool = False, *, tag: str = "",
                 tags: list[str] | tuple[str, ...] = (), sort: str = "default") -> list[dict]:
    """First page (up to 30); requires the user's own Steam Web API user key in KEY_ENV.

    No saved keys or publisher credentials. Only QueryFiles receives the key, over TLS
    in a non-redirected header; the public details requests intentionally receive none.
    """
    query = _query_text(query)
    selected = _filters(collections, tag, tags, sort)
    key = os.environ.get(KEY_ENV, "").strip()
    if not key:
        raise WorkshopError(f"应用内搜索需要你自己的 Steam Web API 用户密钥（环境变量 {KEY_ENV}）。网页搜索免密钥。")
    if not re.fullmatch(r"[!-~]{1,128}", key):
        raise WorkshopError("个人 Web API 密钥格式无效。请检查配置，或改用网页搜索。")
    ranking = (12 if query else 3) if sort == "default" else _SORT_ARGS[sort][1]
    options = {"query_type": ranking, "page": 1, "cursor": "*", "language": _ZH_CN,
               "numperpage": _SEARCH_LIMIT, "appid": APP_ID, "filetype": 1 if collections else 0,
               "search_text": query, "ids_only": False, "return_short_description": False}
    if ranking == 3:
        options["days"] = 7
    if selected:
        options["requiredtags"] = list(selected)
        options["match_all_tags"] = True
    deadline = monotonic() + 25
    reply = _request(_SEARCH, {"input_json": json.dumps(options, ensure_ascii=False)}, deadline, key=key)
    if "publishedfiledetails" not in reply and _as_number(reply.get("total")) == 0:
        return []
    rows = _rows(reply, "publishedfiledetails")
    if len(rows) > _SEARCH_LIMIT:
        raise _bad_reply()
    localized = {}
    for row in rows:
        if "result" in row and not _check_status(row, allow_hidden=True):
            continue
        ident = _digits(row.get("publishedfileid"))
        if not ident:
            raise _bad_reply()
        if ident not in localized:
            localized[ident] = row
    originals = _details(list(localized), deadline)
    for item in originals:
        row = localized[item["id"]]
        # A locale request can fall back. Do not assert authorship or infer a language
        # from a title. Show separate Steam-returned alternatives only when distinct.
        # Requested language or differing words alone do not establish provenance.
        if _as_number(row.get("language")) != _ZH_CN:
            continue
        for src, default, out in (("title", "original_title", "steam_title_zh"),
                                  ("file_description", "description", "steam_description_zh")):
            alternate = _public_text(row.get(src))
            if alternate.strip() and alternate.strip() != item[default].strip():
                item[out] = alternate
    return originals
