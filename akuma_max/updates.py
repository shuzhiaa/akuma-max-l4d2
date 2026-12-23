"""Manual GitHub release checks and verified portable downloads. No import-time I/O.

Uses only this project's public endpoints and GitHub's release-asset service. The
digest binds the saved bytes to release metadata; it is not a publisher signature.
"""
from __future__ import annotations

from contextlib import closing
from dataclasses import dataclass
from hashlib import sha256
import http.client
import json
import math
import os
from pathlib import Path
import queue
import re
import ssl
import stat
import tempfile
import threading
import time
from urllib.parse import quote, unquote, urlsplit
import zipfile


REPO = "shuzhiaa/akuma-max-l4d2"
RELEASES_URL = f"https://github.com/{REPO}/releases"
_API = f"https://api.github.com/repos/{REPO}/releases"
_LATEST, _LIST = _API + "/latest", _API + "?per_page=1"
_CDNS = {"release-assets.githubusercontent.com", "objects.githubusercontent.com",
         "github-releases.githubusercontent.com"}
_SUM = "SHA256SUMS.txt"
MAX_ZIP = 256 * 1024 * 1024
_META_LIMIT, _SUM_LIMIT, _CHUNK = 1024 * 1024, 64 * 1024, 64 * 1024
_SLOTS = threading.BoundedSemaphore(2)
_PAUSE_LOCK = threading.Lock()
_pause_until = 0.0
_NUM = r"(0|[1-9][0-9]*)"
_IDS = r"([A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*)"
_VERSION = re.compile(r"v?" + r"\.".join([_NUM] * 3) + r"(?:-" + _IDS + r")?(?:\+" + _IDS + r")?")
_SHA = re.compile(r"[0-9a-fA-F]{64}")


class UpdateError(ValueError):
    """Safe text for the UI; never contains a redirect URL, credentials or response body."""
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class Asset:
    name: str
    size: int
    url: str
    sha256: str
    digest_source: str
    api_url: str = ""


@dataclass(frozen=True)
class CheckResult:
    state: str
    tag: str
    release_url: str
    asset: Asset | None
    detail: str
    latency_ms: int


@dataclass(frozen=True)
class NodeStatus:
    name: str
    ok: bool
    detail: str
    latency_ms: int | None


def _version_key(value):
    m = _VERSION.fullmatch(value) if isinstance(value, str) and len(value) <= 80 else None
    if not m:
        raise UpdateError("version", "版本号不是受支持的 SemVer 格式。")
    major, minor, patch, pre, _build = m.groups()
    words = pre.split(".") if pre else []
    if any(x.isdigit() and len(x) > 1 and x.startswith("0") for x in words):
        raise UpdateError("version", "预发布版本号中的数字不能有多余的前导零。")
    parts = tuple((0, int(x)) if x.isdigit() else (1, x) for x in words)
    return (int(major), int(minor), int(patch), pre is None, parts)


def compare_versions(a: str, b: str) -> int:
    left, right = _version_key(a), _version_key(b)
    return (left > right) - (left < right)


def _stable(tag):
    if not _version_key(tag)[3]:
        raise UpdateError("metadata", "GitHub 的最新条目是预发布标签，未作为正式更新。")


def _package(tag):
    _stable(tag)
    return f"AkumaMax-{tag.removeprefix('v')}-Windows-x64.zip"


def _asset_url(tag, name):
    return RELEASES_URL + "/download/" + quote(tag, safe="") + "/" + quote(name, safe="")


def _release_page(tag):
    return RELEASES_URL + "/tag/" + quote(tag, safe="")


def _equals_url(value, url):
    # '+' is a literal in path segments. Different clients escape it differently.
    return isinstance(value, str) and value in (url, url.replace("%2B", "+"))


def _api_asset_url(url):
    return isinstance(url, str) and re.fullmatch(re.escape(_API) + r"/assets/[1-9][0-9]{0,18}", url) is not None


def _parts(url):
    if (not isinstance(url, str) or not 0 < len(url) <= 8192 or
            any(not 33 <= ord(c) <= 126 for c in url) or "\\" in url or "#" in url):
        raise UpdateError("location", "地址或重定向不在本项目的官方 HTTPS 路径内。")
    try:
        p = urlsplit(url)
        if (p.scheme != "https" or p.netloc not in ({"api.github.com", "github.com"} | _CDNS)
                or not p.path.startswith("/") or "\\" in unquote(p.path)
                or any(x in (".", "..") for x in unquote(p.path).split("/"))):
            raise ValueError
    except ValueError:
        raise UpdateError("location", "已拒绝非官方或不安全的地址。") from None
    return p


def _initial(url, mode):
    _parts(url)
    if mode == "json" and url in (_LATEST, _LIST):
        return
    if mode == "page" and url == RELEASES_URL:
        return
    if mode in ("zip", "sums", "sample"):
        if _api_asset_url(url):
            return
        prefix = RELEASES_URL + "/download/"
        pieces = url[len(prefix):].split("/") if url.startswith(prefix) else []
        if len(pieces) == 2:
            tag = unquote(pieces[0])
            name = _SUM if mode == "sums" else _package(tag)
            if _equals_url(url, _asset_url(tag, name)):
                return
    raise UpdateError("location", "只能请求本项目已核对的官方路径。")


def _redirect(url, mode):
    p = _parts(url)
    if mode not in ("zip", "sums", "sample") or p.netloc not in _CDNS or p.path == "/":
        raise UpdateError("location", "已拦截非 GitHub 附件服务的跳转。")
    return url


class _Budget:
    def __init__(self, seconds, cancel=None):
        self.end = time.monotonic() + seconds
        self.cancel = cancel

    def left(self):
        if self.cancel is not None and self.cancel.is_set():
            raise UpdateError("cancelled", "已取消。")
        left = self.end - time.monotonic()
        if left <= 0:
            raise UpdateError("timeout", "本次检查或传输已超时，请稍后手动重试。")
        return left


def _http_error(status, headers, host, secondary=False):
    global _pause_until
    remaining = headers.get("x-ratelimit-remaining", "")
    retry = headers.get("retry-after", "")
    reset = headers.get("x-ratelimit-reset", "")
    if status == 429 or (status == 403 and (remaining == "0" or retry or secondary)):
        seconds = 60
        if remaining == "0" and re.fullmatch(r"[0-9]{1,12}", reset):
            seconds = max(1, int(reset) - int(time.time()))
        if re.fullmatch(r"[0-9]{1,9}", retry):
            seconds = max(1, int(retry))
        if host == "api.github.com":
            with _PAUSE_LOCK:
                _pause_until = max(_pause_until, time.monotonic() + seconds)
        return UpdateError("rate_limit", f"GitHub 限流（HTTP {status}），请至少等 {seconds} 秒再试。")
    if status == 403:
        return UpdateError("forbidden", "GitHub 拒绝此次访问（403）；也可能是访问频率限制。")
    if status == 404:
        return UpdateError("not_found", "公开接口找不到对应条目（404）。")
    if 500 <= status < 600:
        return UpdateError("unavailable", f"GitHub 服务暂不可用（HTTP {status}）。")
    return UpdateError("http", f"GitHub 未返回所需内容（HTTP {status}）。")


def _length(headers):
    raw = headers.get("content-length")
    if raw is None:
        return None
    if not re.fullmatch(r"[0-9]{1,19}", raw):
        raise UpdateError("size", "响应中的文件长度无效。")
    return int(raw)


def _wire(url, mode, size, budget, stopped):
    """No filesystem or UI access. Follow at most three checked HTTPS redirects."""
    _initial(url, mode)
    def left():
        if stopped.is_set():
            raise UpdateError("cancelled", "已停止传输。")
        return budget.left()
    for hop in range(4):
        p = _parts(url)
        headers = {"User-Agent": "AkumaMax-Updates/1", "Accept-Encoding": "identity", "Connection": "close"}
        headers["Accept"] = {"json": "application/vnd.github+json", "page": "text/html"}.get(
            mode, "application/octet-stream")
        if p.netloc == "api.github.com":
            with _PAUSE_LOCK:
                wait = math.ceil(_pause_until - time.monotonic())
            if wait > 0:
                raise UpdateError("rate_limit", f"GitHub 限流中，请等 {wait} 秒再试。")
            headers["X-GitHub-Api-Version"] = "2026-03-10"
        if mode == "sample":
            headers["Range"] = "bytes=0-0"
        # HTTPSConnection connects directly; never accepts credentials, proxy URLs or insecure TLS.
        context = ssl.create_default_context()
        conn = http.client.HTTPSConnection(p.netloc, timeout=min(7, left()), context=context)
        try:
            conn.request("HEAD" if mode == "page" else "GET",
                         p.path + ("?" + p.query if p.query else ""), headers=headers)
            with conn.getresponse() as res:
                left()
                if res.status in (301, 302, 303, 307, 308):
                    if hop == 3:
                        raise UpdateError("location", "GitHub 附件跳转次数过多。")
                    url = _redirect(res.getheader("Location"), mode)
                    continue
                meta = {k.lower(): v for k, v in res.getheaders()}
                if res.status not in ((200, 206) if mode == "sample" else (200,)):
                    secondary = False
                    if (res.status == 403 and p.netloc == "api.github.com"
                            and "json" in meta.get("content-type", "").lower()
                            and not meta.get("retry-after") and meta.get("x-ratelimit-remaining") != "0"):
                        # Some secondary 403s have no rate headers. Never echo the body.
                        try:
                            info = json.loads(res.read(4097).decode("utf-8"))
                            msg = info.get("message", "") if isinstance(info, dict) else ""
                            secondary = isinstance(msg, str) and "rate limit" in msg.lower()
                        except (UnicodeError, ValueError, RecursionError):
                            pass
                    raise _http_error(res.status, meta, p.netloc, secondary)
                mime = meta.get("content-type", "").split(";", 1)[0].strip().lower()
                if mode == "page":
                    if mime != "text/html":
                        raise UpdateError("content", "发布页面没有返回 HTML。")
                    return
                if mode == "json" and mime not in ("application/json", "application/vnd.github+json"):
                    raise UpdateError("content", "更新接口没有返回 JSON，可能是拦截页面。")
                if mode != "json" and ("html" in mime or "json" in mime):
                    raise UpdateError("content", "附件接口返回了网页或错误信息，不是文件。")
                if meta.get("content-encoding", "identity").lower() != "identity":
                    raise UpdateError("content", "返回内容使用了未请求的传输编码。")
                count = _length(meta)
                if mode == "sample":
                    if (res.status == 206 and (meta.get("content-range", "") != f"bytes 0-0/{size}"
                                               or count not in (1, None))):
                        raise UpdateError("range", "附件没有返回所请求的第一个字节范围。")
                    if res.status == 200 and count not in (size, None):
                        raise UpdateError("size", "文件大小与发布记录不一致。")
                    first = res.read(1)
                    if len(first) != 1:
                        raise UpdateError("content", "附件没有返回数据。")
                    yield first
                    return  # Server may ignore Range. Never consume the full ZIP for a probe.
                limit = _META_LIMIT if mode == "json" else size
                if count is not None and ((mode != "json" and count != size) or count > limit):
                    raise UpdateError("size", "响应长度超限，或与发布记录不符。")
                total = 0
                while True:
                    left()
                    block = res.read1(min(_CHUNK, limit - total + 1))
                    if not block:
                        break
                    total += len(block)
                    if total > limit:
                        raise UpdateError("size", "响应超过约定大小。")
                    yield block
                if (count is not None and total != count) or (mode != "json" and total != size):
                    raise UpdateError("truncated", "传输提前结束，文件不完整。")
                return
        finally:
            conn.close()


def _stream(url, mode, size, budget):
    """Bound DNS/handshake/read stalls independently of the platform socket resolver.

    Only this calling thread receives bytes or writes a file. Abandoned workers
    have no disk access, no progress callbacks and at most two bounded buffers.
    """
    budget.left()
    if not _SLOTS.acquire(blocking=False):
        raise UpdateError("busy", "上一次网络连接尚未释放，请稍后再试。")
    q = queue.Queue(maxsize=2)
    stop = threading.Event()

    def put(item):
        while not stop.is_set():
            try:
                q.put(item, timeout=.1)
                break
            except queue.Full:
                pass

    def produce():
        try:
            with closing(_wire(url, mode, size, budget, stop)) as blocks:
                for block in blocks:
                    put(block)
                    if stop.is_set():
                        return
        except UpdateError as exc:
            put(exc)
        except (ssl.SSLError, ssl.CertificateError):
            put(UpdateError("tls", "GitHub 的 HTTPS 验证失败；未关闭证书校验。"))
        except (TimeoutError, OSError, http.client.HTTPException):
            put(UpdateError("transport", "该官方入口未完成连接或传输，请检查网络。"))
        except Exception:
            put(UpdateError("protocol", "未能解析 GitHub 的响应。"))
        finally:
            _SLOTS.release()
            put(None)

    try:
        threading.Thread(target=produce, name="akuma-github", daemon=True).start()
    except BaseException:
        _SLOTS.release()
        raise
    try:
        idle_until = time.monotonic() + 11
        while True:
            remaining = min(budget.left(), idle_until - time.monotonic())
            if remaining <= 0:
                raise UpdateError("transport", "该官方入口长时间没有响应。")
            try:
                item = q.get(timeout=min(.1, remaining))
            except queue.Empty:
                continue
            budget.left()
            if item is None:
                return
            if isinstance(item, UpdateError):
                raise item
            idle_until = time.monotonic() + 11
            yield item
    finally:
        stop.set()


def _json(url, budget):
    try:
        body = b"".join(_stream(url, "json", 0, budget))
        return json.loads(body.decode("utf-8"))
    except (UnicodeError, ValueError, RecursionError) as exc:
        if isinstance(exc, UpdateError):
            raise
        raise UpdateError("metadata", "公开接口返回的版本记录不是有效 JSON。") from None


def _release(budget):
    try:
        row = _json(_LATEST, budget)
    except UpdateError as exc:
        if exc.code != "not_found":
            raise
        # A 404 by itself also covers inaccessible/renamed repositories.
        rows = _json(_LIST, budget)
        if not isinstance(rows, list) or len(rows) > 1 or (rows and not isinstance(rows[0], dict)):
            raise UpdateError("metadata", "无法确认发布列表。")
        detail = "官方发布列表可访问，目前还没有公开的 Release。" if not rows else "官方发布列表可访问，但尚未提供 latest 正式版。"
        return None, detail
    if (not isinstance(row, dict) or row.get("draft") is not False or
            row.get("prerelease") is not False or not isinstance(row.get("assets"), list)):
        raise UpdateError("metadata", "未取得完整的公开正式版记录。")
    tag = row.get("tag_name")
    _stable(tag)
    # Browser links are derived, not taken from arbitrary response fields.
    if not _equals_url(row.get("html_url"), _release_page(tag)):
        raise UpdateError("location", "发布记录不属于本项目的正式版页面。")
    return row, ""


@dataclass(frozen=True)
class _File:
    name: str
    size: int
    url: str
    api_url: str
    digest: str


def _file(row, name, max_size):
    matches = [a for a in row["assets"] if isinstance(a, dict) and a.get("name") == name]
    if not matches:
        return None
    if len(matches) != 1:
        raise UpdateError("metadata", "发布附件重名，无法安全选择。")
    item = matches[0]
    url = _asset_url(row["tag_name"], name)
    size = item.get("size")
    if item.get("state") != "uploaded" or type(size) is not int or not 0 < size <= max_size:
        raise UpdateError("size", "附件没有上传完成，或大小超限。")
    if not _equals_url(item.get("browser_download_url"), url):
        raise UpdateError("location", "附件链接与本项目、版本或文件名不符。")
    ident = item.get("id")
    api_url = f"{_API}/assets/{ident}" if type(ident) is int and 0 < ident < 10**19 else ""
    if not api_url or item.get("url") != api_url:
        raise UpdateError("location", "附件的官方 API 编号或路径不正确。")
    raw = item.get("digest")
    if raw is not None and raw != "":
        if not isinstance(raw, str) or not re.fullmatch(r"sha256:[a-fA-F0-9]{64}", raw):
            raise UpdateError("digest", "GitHub 返回的摘要格式不受支持，已停用下载。")
        digest = raw[7:].lower()
    else:
        digest = ""
    return _File(name, size, url, api_url, digest)


def _manifest_digest(data, filename):
    """Accept exactly one literal basename, never a path, substring or partial match."""
    try:
        lines = data.decode("utf-8-sig").splitlines()
    except UnicodeError:
        raise UpdateError("digest", "校验清单不是有效的 UTF-8 文本。") from None
    found = []
    for line in lines:
        if not line:
            continue
        m = re.fullmatch(r"([0-9a-fA-F]{64}) [ *]([A-Za-z0-9._+ /-]{1,220})", line)
        if not m or any(part in ("", ".", "..") for part in m[2].split("/")):
            raise UpdateError("digest", "校验清单含无效的文件名或摘要。")
        if m[2] == filename:
            found.append(m[1].lower())
    if len(found) != 1:
        raise UpdateError("digest", "校验清单没有唯一对应的 Windows x64 ZIP 记录。")
    return found[0]


_RETRYABLE = {"transport", "unavailable", "not_found", "truncated"}


def _routes(file, action, budget):
    """Try the second official asset route once, never bypass a trust/rate-limit error."""
    try:
        return action(file.url)
    except UpdateError as exc:
        if exc.code not in _RETRYABLE or not file.api_url:
            raise
    budget.left()
    return action(file.api_url)


def _verified_asset(row, budget):
    tag = row["tag_name"]
    file = _file(row, _package(tag), MAX_ZIP)
    if file is None:
        return None, "没有此版本的 Windows x64 便携 ZIP；不会误选源码包。"
    digest, source = file.digest, "GitHub API"
    if not digest:
        sums = _file(row, _SUM, _SUM_LIMIT)
        if sums is None:
            return None, "缺少可核对的 SHA-256，已停用软件下载。"
        def get_sums(url):
            return b"".join(_stream(url, "sums", sums.size, budget))
        data = _routes(sums, get_sums, budget)
        if sums.digest and sha256(data).hexdigest() != sums.digest:
            raise UpdateError("digest", "校验清单自身与 GitHub 摘要不符。")
        digest, source = _manifest_digest(data, file.name), _SUM
    asset = Asset(file.name, file.size, file.url, digest, source, file.api_url)
    return asset, f"便携包可供下载，保存前将对照 {source} 核验 SHA-256。"


def _ms(start):
    return round((time.monotonic() - start) * 1000)


def check_update(current_version: str, cancel=None) -> CheckResult:
    """Only call after a user action. Returns a fixed-project canonical browser URL."""
    _version_key(current_version)
    budget, start = _Budget(25, cancel), time.monotonic()
    row, detail = _release(budget)
    latency = _ms(start)
    if row is None:
        return CheckResult("no_release", "", RELEASES_URL, None, detail, latency)
    tag = row["tag_name"]
    cmp = compare_versions(tag, current_version)
    state = "newer" if cmp > 0 else "ahead" if cmp < 0 else "current"
    if state == "ahead":
        asset, detail = None, "本机版本较新，不提供降级下载。"
    else:
        try:
            asset, detail = _verified_asset(row, budget)
        except UpdateError as exc:
            if exc.code in ("cancelled", "timeout"):
                raise
            asset, detail = None, f"已查到正式版，但不能安全下载：{exc}"
    budget.left()
    return CheckResult(state, tag, _release_page(tag), asset, detail, latency)


def probe_nodes(cancel=None) -> tuple[NodeStatus, ...]:
    """Separate website, verified Releases API and one-byte real asset observations."""
    rows = []
    budget = _Budget(12, cancel)
    start = time.monotonic()
    try:
        tuple(_stream(RELEASES_URL, "page", 0, budget))
        rows.append(NodeStatus("项目发布页", True, "页面已响应（HTTP 200）；不代表附件可下载。", _ms(start)))
    except UpdateError as exc:
        if exc.code == "cancelled":
            raise
        rows.append(NodeStatus("项目发布页", False, str(exc), _ms(start)))
    budget = _Budget(19, cancel)
    start = time.monotonic()
    file = None
    try:
        row, why = _release(budget)
        rows.append(NodeStatus("版本 API", True, why or "已读取有效的最新正式版记录。", _ms(start)))
        if row is not None:
            try:
                file = _file(row, _package(row["tag_name"]), MAX_ZIP)
                why = "" if file else "没有此版本的 Windows x64 便携 ZIP。"
            except UpdateError as exc:
                why = str(exc)
    except UpdateError as exc:
        if exc.code == "cancelled":
            raise
        rows.append(NodeStatus("版本 API", False, str(exc), _ms(start)))
        why = "未能取得可核对的版本记录。"
    if not file:
        return (*rows, NodeStatus("附件链路", False, "未测试：" + why, None))
    budget = _Budget(18, cancel)
    start = time.monotonic()
    def sample(url):
        if b"".join(_stream(url, "sample", file.size, budget)) != b"P":
            raise UpdateError("content", "首字节不像 ZIP，不能确认附件链路。")
        return "发布页附件" if url == file.url else "Release Assets API 备用入口"
    try:
        route = _routes(file, sample, budget)
        rows.append(NodeStatus("附件链路", True, f"{route}已返回 ZIP 的首字节；未下载整包或测速。", _ms(start)))
    except UpdateError as exc:
        if exc.code == "cancelled":
            raise
        rows.append(NodeStatus("附件链路", False, str(exc), _ms(start)))
    return tuple(rows)


def _local_volume(path):
    if os.name != "nt":
        return True
    import ctypes
    # Removable, fixed or RAM disk; mapped SMB/unknown/no-root and CD are not destinations.
    return ctypes.windll.kernel32.GetDriveTypeW(str(path.anchor)) in (2, 3, 6)


def _reparse(st):
    return stat.S_ISLNK(st.st_mode) or bool(
        getattr(st, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def _directory(value):
    if not value or not isinstance(value, (str, os.PathLike)):
        raise UpdateError("directory", "请明确选择一个现有的本机目录。")
    path = Path(value)
    if (not path.is_absolute() or str(path).startswith(("//", "\\\\")) or
            ".." in path.parts or not _local_volume(path)):
        raise UpdateError("directory", "请选择本机已存在的绝对目录，不支持网络路径。")
    # Walk top down, never probe a child through an unvalidated junction.
    try:
        for part in (*reversed(path.parents), path):
            st = part.lstat()
            if _reparse(st) or not stat.S_ISDIR(st.st_mode):
                raise UpdateError("directory", "保存目录不能经过符号链接、文件或目录联接。")
    except OSError:
        raise UpdateError("directory", "所选本机目录不存在或无法读取。") from None
    return path


def _id(st):
    return st.st_dev, st.st_ino


def _fingerprint(st):
    return (_id(st), st.st_size, st.st_mtime_ns)


def _same_regular(path, identity):
    st = path.lstat()
    if _reparse(st) or not stat.S_ISREG(st.st_mode) or _id(st) != identity:
        raise UpdateError("changed", "临时文件的身份已变化；没有使用或删除替代文件。")
    return st


def _saved_digest(path, identity, asset, budget):
    """Rehash actual staged bytes (not just the transport) before committing the name."""
    st = _same_regular(path, identity)
    if st.st_size != asset.size:
        raise UpdateError("size", "落盘后的大小与发布记录不一致，未交付文件。")
    with path.open("rb") as saved:
        if _fingerprint(os.fstat(saved.fileno())) != _fingerprint(st):
            raise UpdateError("changed", "临时文件已变化，未交付文件。")
        digest, total = sha256(), 0
        while True:
            budget.left()
            block = saved.read(min(_CHUNK, asset.size - total + 1))
            if not block:
                break
            total += len(block)
            if total > asset.size:
                raise UpdateError("size", "落盘文件超出发布大小，未交付文件。")
            digest.update(block)
        if total != asset.size or digest.hexdigest() != asset.sha256.lower():
            raise UpdateError("digest", "落盘文件的 SHA-256 与该版本不符，未交付文件。")
        saved.seek(0)
        if saved.read(4) != b"PK\x03\x04" or not zipfile.is_zipfile(saved):
            raise UpdateError("content", "附件不是预期的便携 ZIP，未保存文件。")
        if _fingerprint(os.fstat(saved.fileno())) != _fingerprint(st):
            raise UpdateError("changed", "文件在校验期间发生变化，未交付文件。")
    return _fingerprint(st)


def _publish(tmp, dest):
    # No TOCTOU overwrite: Windows rename fails if dest now exists. On POSIX
    # link creates the completed destination or fails if that name is occupied.
    if os.name == "nt":
        os.rename(tmp, dest)
    else:
        os.link(tmp, dest)


def download_update(result: CheckResult, directory, cancel=None, progress=None) -> Path:
    """Save to the already confirmed directory; do not overwrite, extract or launch."""
    budget = _Budget(300, cancel)
    budget.left()
    if not isinstance(result, CheckResult) or result.state not in ("newer", "current") or result.asset is None:
        raise UpdateError("asset", "请先检查版本，并选择有校验信息的 Windows x64 便携包。")
    tag, asset = result.tag, result.asset
    if (not isinstance(asset, Asset) or asset.name != _package(tag) or
            result.release_url != _release_page(tag) or asset.url != _asset_url(tag, asset.name) or
            not _api_asset_url(asset.api_url) or type(asset.size) is not int or not 0 < asset.size <= MAX_ZIP or
            not isinstance(asset.sha256, str) or not _SHA.fullmatch(asset.sha256) or
            asset.digest_source not in ("GitHub API", _SUM)):
        raise UpdateError("asset", "下载信息不完整或不属于本项目。")
    temp = None
    try:
        folder = _directory(directory)
        folder_id = _id(folder.lstat())
        dest = folder / asset.name
        if os.path.lexists(dest):
            raise FileExistsError
        with tempfile.NamedTemporaryFile(prefix=".akuma-", suffix=".part", dir=folder, delete=False) as out:
            identity = _id(os.fstat(out.fileno()))
            temp = Path(out.name)
            def transfer(url):
                out.seek(0)
                out.truncate(0)
                digest, received = sha256(), 0
                with closing(_stream(url, "zip", asset.size, budget)) as chunks:
                    for block in chunks:
                        budget.left()
                        received += len(block)
                        if received > asset.size:
                            raise UpdateError("size", "文件超过发布记录大小。")
                        digest.update(block)
                        out.write(block)
                        if progress is not None:
                            progress(received, asset.size)
                if received != asset.size:
                    raise UpdateError("truncated", "下载不完整。")
                if digest.hexdigest() != asset.sha256.lower():
                    raise UpdateError("digest", "下载内容的 SHA-256 与该版本不符，未保存文件。")
            _routes(asset, transfer, budget)
            out.flush()
            os.fsync(out.fileno())
        budget.left()
        if _id(_directory(folder).lstat()) != folder_id:
            raise UpdateError("changed", "保存目录已被替换，未交付文件。")
        token = _saved_digest(temp, identity, asset, budget)
        budget.left()
        if _id(_directory(folder).lstat()) != folder_id or _fingerprint(_same_regular(temp, identity)) != token:
            raise UpdateError("changed", "保存目录或文件已发生变化，未交付文件。")
        _publish(temp, dest)
        if os.name == "nt":
            temp = None  # Already renamed: never unlink a new object at the old name.
        return dest
    except FileExistsError:
        raise UpdateError("exists", "目录里已有同名文件，不会覆盖。请选择其他目录。") from None
    except OSError:
        raise UpdateError("disk", "无法在所选目录安全保存文件，请检查权限和可用空间。") from None
    finally:
        if temp is not None:
            try:
                if _id(_directory(folder).lstat()) != folder_id:
                    raise UpdateError("changed", "保存目录已变化，没有删除目录中的其他文件。")
                _same_regular(temp, identity)
                temp.unlink()
            except FileNotFoundError:
                pass
            except OSError:
                raise UpdateError("cleanup", "未能清理临时文件，请检查所选目录中的 .akuma-*.part。") from None
