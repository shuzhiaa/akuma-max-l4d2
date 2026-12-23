"""Offline terminology hints and an explicitly confirmed, one-item DeepL translation.

No clipboard, files, passwords, Steam IDs, cookies, local filenames, or other items
are read or attached. The UI supplies only the selected public title and description.
https://developers.deepl.com/api-reference/translate/request-translation
https://developers.deepl.com/docs/getting-started/auth
"""
from __future__ import annotations

import json
import os
import re
from http.client import HTTPException
from threading import Event, Lock, Thread
from time import monotonic
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

KEY_ENV = "DEEPL_AUTH_KEY"
ENDPOINT_ENV = "AKUMA_DEEPL_ENDPOINT"
_FREE = "https://api-free.deepl.com/v2/translate"
_PRO = "https://api.deepl.com/v2/translate"
_MAX_CHARS = 24_000
_MAX_REPLY = 512 * 1024
_LIMIT = 15.0
_LANE = Lock()
_TIMEOUT = "等待 DeepL 超时。请求可能已处理，不会自动重试；原文仍保留。"


class TranslationError(Exception):
    """Safe for display. Does not include submitted text, keys or upstream diagnostics."""


# Wording hints only, not a classifier or a sentence translator. Alternate spellings
# and plurals share an entry; the actually matched source spelling is shown to the user.
_TERMS = {
    "急救包": "first aid kit|first aid kits|medkit|medkits|medical kit",
    "除颤器": "defibrillator|defibrillators|defib",
    "止痛药": "pain pills|painkillers", "肾上腺素": "adrenaline shot|adrenaline",
    "战役": "campaign|campaigns", "章节": "chapter|chapters", "终章": "finale|finales",
    "安全屋": "safe room|safe rooms|saferoom|saferooms",
    "救援房间": "rescue closet|rescue closets",
    "幸存者": "survivor|survivors", "普通感染者": "common infected",
    "特殊感染者": "special infected", "罕见普通感染者": "uncommon infected|uncommon common infected",
    "尸潮": "horde|hordes|crescendo event", "感染者": "infected",
    "合作模式": "co op|coop|cooperative", "对抗模式": "versus|versus mode",
    "写实对抗": "realism versus", "写实模式": "realism|realism mode",
    "清道夫模式": "scavenge|scavenge mode", "生存模式": "survival mode|survival",
    "突变模式": "mutation|mutations", "单人模式": "single player|singleplayer",
    "多人模式": "multiplayer|multi player", "地图": "map|maps",
    "敌人生成与节奏控制系统": "ai director|the director",
    "导航网格": "navigation mesh|nav mesh|navmesh",
    "第一人称模型": "viewmodel|view model|viewmodels|view models",
    "场景模型": "worldmodel|world model|worldmodels|world models",
    "第一人称": "first person", "第三人称": "third person",
    "动画": "animation|animations", "重新制作的动画": "reanimation|reanimations",
    "重新绘制的贴图": "retexture|retextures|retextured", "皮肤替换": "reskin|reskins",
    "模型": "model|models", "贴图": "texture|textures", "粒子效果": "particle effects",
    "界面显示": "hud|heads up display", "用户界面": "user interface|ui",
    "声音包": "sound pack|soundpack|sound packs", "音效": "sound effects|sfx",
    "配音": "voice lines|voice pack|voiceover", "字幕": "subtitles|captions",
    "替换内容": "replacement|replacements|replaces", "附加内容": "add on|addon|addons|add ons",
    "脚本": "script|scripts", "游戏脚本系统": "vscript|vscripts",
    "游戏资源包格式": "vpk", "依赖项目": "dependency|dependencies|required items|required item",
    "冲突": "conflict|conflicts|conflicting", "兼容": "compatible|compatibility",
    "不兼容": "incompatible|incompatibility", "客户端侧": "client side|clientside",
    "服务器侧": "server side|serverside", "专用服务器": "dedicated server|dedicated servers",
    "本地服务器": "local server|listen server", "排错": "troubleshooting",
    "变更说明": "changelog|change log|patch notes", "载入顺序": "load order",
    "近战": "melee", "投掷物": "throwable|throwables", "物品": "item|items",
    "换弹动画": "reload animation|reload animations",
    "尼克": "nick", "教练": "coach", "罗谢尔": "rochelle", "埃利斯": "ellis",
    "比尔": "bill", "弗朗西斯": "francis", "路易斯": "louis", "佐伊": "zoey",
    "烟鬼": "smoker", "猎人": "hunter", "呕吐者": "boomer", "骑师": "jockey",
    "冲锋者": "charger", "喷吐者": "spitter", "坦克": "tank", "女巫": "witch",
}
_LOOKUP = {alias: hint for hint, aliases in _TERMS.items() for alias in aliases.split("|")}
_SEP = re.compile(r"[\s_-]+", re.ASCII)
_PATTERN = re.compile(
    r"(?<![A-Za-z0-9])(?:"
    + "|".join(re.escape(t).replace(r"\ ", r"[\s_-]+") for t in sorted(_LOOKUP, key=len, reverse=True))
    + r")(?![A-Za-z0-9])", re.IGNORECASE | re.ASCII,
)


def annotate_terms(text: str) -> list[tuple[str, str]]:
    """Unique (source spelling, Chinese hint) pairs in order; never rewrites or transmits text."""
    if not isinstance(text, str):
        raise TranslationError("术语提示需要文字。")
    if len(text) > 200_000:
        raise TranslationError("文本过长，无法一次标注术语；原文未改动。")
    results, seen = [], set()
    for match in _PATTERN.finditer(text):
        spelling = match.group(0)
        hint = _LOOKUP[_SEP.sub(" ", spelling.lower())]
        if hint not in seen:
            seen.add(hint)
            results.append((spelling, hint))
    return results


def _config() -> tuple[str, str]:
    key = os.environ.get(KEY_ENV, "").strip()
    if not key:
        raise TranslationError("需要在环境变量 DEEPL_AUTH_KEY 配置你自己的 DeepL API 密钥。离线术语提示无需密钥。")
    if not re.fullmatch(r"[!-~]{1,256}", key):
        raise TranslationError("DeepL 密钥格式无效。")
    url = os.environ.get(ENDPOINT_ENV, "").strip() or (_FREE if key.endswith(":fx") else _PRO)
    if url not in (_FREE, _PRO):
        raise TranslationError("仅允许 DeepL 官方 Free/Pro HTTPS 翻译接口。请检查 AKUMA_DEEPL_ENDPOINT。")
    return url, key


def provider_host() -> str:
    """Local check for the per-item consent dialog. No network and no key returned."""
    url, _ = _config()
    return urlsplit(url).hostname


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _post(url: str, key: str, payload: bytes, count: int, stop: Event, deadline: float) -> list[str]:
    req = Request(url, data=payload, method="POST",
                  headers={"Content-Type": "application/json", "Accept": "application/json"})
    req.add_unredirected_header("Authorization", "DeepL-Auth-Key " + key)
    if stop.is_set() or monotonic() >= deadline:
        raise TranslationError(_TIMEOUT)
    try:
        with build_opener(_NoRedirect()).open(req, timeout=min(9.0, max(0.01, deadline - monotonic()))) as resp:
            buf = bytearray()
            while not stop.is_set() and monotonic() < deadline:
                part = resp.read1(32 * 1024)
                if not part:
                    break
                buf.extend(part)
                if len(buf) > _MAX_REPLY:
                    raise TranslationError("DeepL 响应过大，未显示译文；原文不变。")
            else:
                raise TranslationError(_TIMEOUT)
    except HTTPError as exc:
        status = exc.code
        exc.close()
        if status in (401, 403):
            raise TranslationError("DeepL 拒绝了密钥，请检查其 Free/Pro 端点是否匹配。") from None
        if status in (429, 456):
            raise TranslationError("DeepL 已限流或配额已用完。未自动重试。") from None
        raise TranslationError(f"DeepL 请求失败（HTTP {status}）。未自动重试。") from None
    except TimeoutError:
        raise TranslationError(_TIMEOUT) from None
    except (URLError, OSError, HTTPException):
        raise TranslationError("无法连接 DeepL。未自动重试，原文不变。") from None
    try:
        result = json.loads(buf.decode("utf-8"))["translations"]
        if not isinstance(result, list) or len(result) != count:
            raise ValueError
        out = [row["text"] for row in result]
        if any(not isinstance(t, str) or not t.strip() or any(0xD800 <= ord(c) <= 0xDFFF for c in t) for t in out):
            raise ValueError
        return out
    except (ValueError, TypeError, KeyError, RecursionError):
        raise TranslationError("DeepL 返回的数据格式不符，未替换原文。") from None


def public_item_texts(item: dict) -> tuple[str, str]:
    """Validate positively public Steam provenance, returning only ORIGINAL words, never a label.

    Call before a consent prompt as well as before sending. Visibility 3 means link-only;
    a retrievable anonymous record or a missing field does not prove a public listing.
    """
    if not isinstance(item, dict) or type(item.get("visibility")) is not int or item["visibility"] != 0:
        raise TranslationError("只允许将 Steam 明确列为公开的工坊条目发送至 DeepL。仅链接可见或可见性未知的条目仍可本地查看、标注术语。")
    ident = item.get("id")
    if (type(item.get("app_id")) is not int or item["app_id"] != 550 or not isinstance(ident, str)
            or not re.fullmatch(r"[1-9][0-9]{0,19}", ident) or int(ident) >= 1 << 64
            or item.get("url") != "https://steamcommunity.com/sharedfiles/filedetails/?id=" + ident):
        raise TranslationError("只能翻译来自求生之路 2 官方工坊的已选条目。")
    title, description = item.get("original_title"), item.get("description")
    if not isinstance(title, str) or not isinstance(description, str):
        raise TranslationError("条目缺少可验证的原文字段，未发送。")
    if not (title.strip() or description.strip()):
        raise TranslationError("当前条目没有可翻译的原文。")
    return title, description


def translate_public_item(item: dict, *, consent: bool = False,
                          expected_host: str | None = None) -> dict[str, str]:
    """Translate only an explicitly public record after per-action consent. Never retries.

    The UI must show the destination and what is sent before passing consent=True.
    No cookies, IDs, local paths, tags, Steam API key or ambient account metadata are attached.
    """
    title, description = public_item_texts(item)
    if consent is not True:
        raise TranslationError("需要你先确认将当前条目的标题与说明发送给 DeepL。")
    url, key = _config()
    if expected_host is not None and expected_host != urlsplit(url).hostname:
        raise TranslationError("翻译端点已变更，请重新确认目的地。")
    if len(title) + len(description) > _MAX_CHARS:
        raise TranslationError(f"单次最多翻译 {_MAX_CHARS} 个字符；未截断，也未发送。")
    texts = [t for t in (title, description) if t.strip()]
    try:
        payload = json.dumps({"text": texts, "target_lang": "ZH-HANS"},
                             ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    except UnicodeError:
        raise TranslationError("文字含无效编码，未发送。") from None
    if len(payload) > 128 * 1024:
        raise TranslationError("文本超过 DeepL 的单次请求大小限制，未发送。")
    lane = _LANE
    if not lane.acquire(blocking=False):
        raise TranslationError("上一条 DeepL 请求仍在处理中。不会重复发送，请稍后查看。")
    done, stop = Event(), Event()
    deadline = monotonic() + _LIMIT
    out: list[str] = []
    errors: list[str] = []

    def work() -> None:
        try:
            reply = _post(url, key, payload, len(texts), stop, deadline)
            if not stop.is_set():
                out.extend(reply)
        except TranslationError as exc:
            errors.append(str(exc))
        except Exception:
            errors.append("读取 DeepL 结果失败，未自动重试。")
        finally:
            lane.release()
            done.set()

    try:
        Thread(target=work, daemon=True, name="Akuma-DeepL-Selected").start()
    except (OSError, RuntimeError):
        lane.release()
        raise TranslationError("无法启动翻译请求。") from None
    try:
        if not done.wait(max(0.0, deadline - monotonic())) or monotonic() >= deadline:
            raise TranslationError(_TIMEOUT)
    finally:
        stop.set()
    if errors:
        raise TranslationError(errors[0])
    if len(out) != len(texts):
        raise TranslationError("没有收到完整译文，原文保留。")
    values = iter(out)
    return {"title_zh": next(values) if title.strip() else "",
            "description_zh": next(values) if description.strip() else ""}
