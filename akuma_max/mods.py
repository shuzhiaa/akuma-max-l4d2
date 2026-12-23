"""Local L4D2 add-ons. No online lookup, game launch or general archive extraction.

Layout / switches: steamcommunity.com/sharedfiles/filedetails/?id=1365880844
Valve's L4D2 Campaign Add-on Tutorial; developer.valvesoftware.com/wiki/VPK_File_Format
Only an already present, uniquely matched boolean in addonlist.txt may be edited.
"""
from __future__ import annotations

import contextlib
import contextvars
import hashlib
import json
import os
import re
import stat
import struct
import tempfile
import uuid
import zlib
from collections import deque
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from . import classification as classify

_LIST_LIMIT = 2 * 1024 * 1024
_TREE_LIMIT = 32 * 1024 * 1024
_ENTRY = struct.Struct("<IHHIIH")


def _reserved_segment(segment):
    """Windows reserved names: use the supported API starting with Python 3.13."""
    checker = getattr(os.path, "isreserved", None)
    if checker is not None:
        return checker(segment)
    return Path(segment).is_reserved()  # Python 3.11 / 3.12


# A drive letter can be an SMB mapping. Query only its root before the first
# filesystem probe. Reuse a drive result within this single read-only refresh,
# never across requests, threads or write operations.
_REFRESH_VOLUMES = contextvars.ContextVar("akuma_mod_refresh_volumes", default=None)


def _drive_type(anchor):
    import ctypes
    return ctypes.windll.kernel32.GetDriveTypeW(anchor)


@contextlib.contextmanager
def _volume_scope():
    token = _REFRESH_VOLUMES.set({})
    try:
        yield
    finally:
        _REFRESH_VOLUMES.reset(token)


def _local_volume(path):
    if os.name != "nt":
        return True
    root = path.anchor.upper()
    seen = _REFRESH_VOLUMES.get()
    if seen is not None and root in seen:
        return seen[root]
    allowed = _drive_type(root) in (2, 3, 6)  # removable, fixed, RAM; fail closed
    if seen is not None:
        seen[root] = allowed
    return allowed


def _literal_stat(path):
    details = path.lstat()
    if (stat.S_ISLNK(details.st_mode) or
            getattr(details, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
        raise ValueError(f"不跟随快捷链接或目录联接：{path.name}")
    return details


def _checked(value, missing=False) -> Path:
    """Resolve only literal absolute local paths, refusing links and NT junctions."""
    if not isinstance(value, (str, os.PathLike)) or not os.fspath(value):
        raise ValueError("请选择完整的本地路径。")
    path = Path(value)
    if not path.is_absolute() or ".." in path.parts or str(path).startswith(("\\\\", "//")):
        raise ValueError("不支持相对路径、跨目录路径或网络位置。")
    if not _local_volume(path):
        raise ValueError("只支持本机磁盘，不读取映射网络驱动器或未知卷。")
    parts = path.parts[1:]
    if any(":" in s or "\0" in s or (os.name == "nt" and
           (s.endswith((" ", ".")) or _reserved_segment(s))) for s in parts):
        raise ValueError("路径包含不安全的文件名。")
    for item in (*reversed(path.parents), path):
        try:
            info = _literal_stat(item)
        except FileNotFoundError:
            if missing:
                continue
            raise
        if item != path and not stat.S_ISDIR(info.st_mode):
            raise ValueError("父路径不是目录。")
    return path


def _dir(value) -> Path:
    p = _checked(value)
    if not stat.S_ISDIR(_literal_stat(p).st_mode):
        raise ValueError("所选路径不是目录。")
    return p


def _file(value) -> Path:
    p = _checked(value)
    if not stat.S_ISREG(_literal_stat(p).st_mode):
        raise ValueError("只允许普通文件。")
    return p


def _game(game_dir) -> Path:
    p = _dir(game_dir)
    data = p if p.name.casefold() == "left4dead2" else p / "left4dead2"
    try:
        _dir(data)
        _file(data / "gameinfo.txt")
    except (FileNotFoundError, NotADirectoryError) as e:
        raise ValueError("请选择包含 left4dead2/gameinfo.txt 的游戏安装目录。") from e
    return data


@contextlib.contextmanager
def _open(value):
    p = _file(value)
    before = p.lstat()
    with p.open("rb") as f:
        if not os.path.samestat(before, os.fstat(f.fileno())):
            raise ValueError("文件在读取前已改变，请重试。")
        yield f


def _read(value, limit: int) -> bytes:
    with _open(value) as f:
        if os.fstat(f.fileno()).st_size > limit:
            raise ValueError("文件太大，不在本工具的安全处理范围内。")
        data = f.read(limit + 1)
    if len(data) > limit:
        raise ValueError("文件在读取时变大，请重试。")
    return data


def _digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _mkdir(value):
    p = _checked(value, missing=True)
    p.mkdir(parents=True, exist_ok=True)
    return _dir(p)


def _make_backup(base, game, kind):
    root = _checked(base, missing=True)
    if root.is_relative_to(game.parent):
        raise ValueError("备份文件夹必须在游戏安装目录之外。")
    _mkdir(root)
    d = root / f"akuma-{kind}-{uuid.uuid4().hex}"
    d.mkdir(mode=0o700)
    return _dir(d)


def _save_new(path, data: bytes):
    path = _checked(path, missing=True)
    with path.open("xb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())


def _record(directory, data):
    ref = directory / "manifest.json"
    _save_new(ref, json.dumps(data, ensure_ascii=False, sort_keys=True).encode("utf-8"))
    return str(ref)


def _load_record(ref, kind, game):
    p = _file(ref)
    if (p.name != "manifest.json" or not re.fullmatch(f"akuma-{kind}-[0-9a-f]{{32}}", p.parent.name)
            or p.is_relative_to(game.parent)):
        raise ValueError("请选择本应用生成的相应备份清单。")
    data = json.loads(_read(p, 16384).decode("utf-8"))
    if (not isinstance(data, dict) or data.get("type") != "akuma-" + kind + "-1"
            or data.get("game") != str(game)):
        raise ValueError("备份不属于这个游戏目录或此操作。")
    return p.parent, data


def _current(path, limit):
    try:
        return _read(path, limit)
    except FileNotFoundError:
        return None


def _atomic(path, new: bytes, old: bytes | None, limit: int):
    """Publish a fully written file. A first installation can never clobber a file."""
    path = _checked(path, missing=True)
    _dir(path.parent)
    fd, name = tempfile.mkstemp(prefix=".akuma-", suffix=".tmp", dir=path.parent)
    temp = Path(name)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(new)
            f.flush()
            os.fsync(f.fileno())
        if _current(path, limit) != old:
            raise ValueError("文件已被其他程序更改；没有覆盖。请刷新。")
        if old is None:
            if os.name == "nt":
                os.rename(temp, path)  # Windows rename refuses an existing destination
            else:
                os.link(temp, path)
        else:
            if _file(path).stat().st_nlink != 1:
                raise ValueError("不覆盖硬链接。")
            os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


@dataclass(frozen=True)
class _Part:
    vpk: Path
    start: int
    end: int
    checksum: int
    prefix: bytes
    archive: int
    offset: int
    size: int


def _entries(path, wanted: Callable[[bytes, bytes, bytes], bool], limit=_TREE_LIMIT, *, observer=None):
    """Read the public v1/v2 directory; retain only requested metadata. Never extract."""
    path = _file(path)
    with _open(path) as f:
        raw = f.read(12)
        if len(raw) != 12:
            raise ValueError("VPK 文件头不完整。")
        magic, version, count = struct.unpack("<III", raw)
        if magic != 0x55AA1234 or version not in (1, 2) or not 1 <= count <= limit:
            raise ValueError("不支持此 VPK 格式或索引大小。")
        size = os.fstat(f.fileno()).st_size
        if version == 2:
            extra = f.read(16)
            if len(extra) != 16:
                raise ValueError("VPK 扩展头不完整。")
            sections = struct.unpack("<4I", extra)
            if 28 + count + sum(sections) > size:
                raise ValueError("VPK 分区越界。")
            end = 28 + count + sections[0]
        else:
            end = size
        if observer is not None:
            observer.reserve(count)
        block = f.read(count)
        if len(block) != count:
            raise ValueError("VPK 目录不完整。")
        start = f.tell()
    pos = 0
    def term():
        nonlocal pos
        i = block.find(b"\0", pos, min(pos + 4097, count))
        if i < 0:
            raise ValueError("VPK 目录字段不完整。")
        result = block[pos:i]
        pos = i + 1
        return result
    matches = {}
    total = 0
    while ext := term():
        while folder := term():
            while name := term():
                total += 1
                if total > 500000 or pos + _ENTRY.size > count:
                    raise ValueError("VPK 目录项无效。")
                crc, pre, arc, off, length, marker = _ENTRY.unpack_from(block, pos)
                pos += _ENTRY.size
                if marker != 0xffff or pos + pre > count:
                    raise ValueError("VPK 目录项已损坏。")
                if observer is not None and not observer.visit(
                        ext, folder, name, arc, off, length, pre, start, end):
                    observer = None
                if wanted(ext, folder, name):
                    parts = ([] if folder == b" " else folder.lower().split(b"/"))
                    parts = parts + [name.lower() + b"." + ext.lower()]
                    if any(x in (b"", b".", b"..") or b"\\" in x or b":" in x for x in parts):
                        raise ValueError("不允许 VPK 内部的跨目录路径。")
                    key = b"/".join(parts).decode("ascii")
                    if key in matches:
                        raise ValueError("VPK 中存在重名资源。")
                    matches[key] = _Part(path, start, end, crc, block[pos:pos+pre], arc, off, length)
                pos += pre
    if pos != count:
        raise ValueError("VPK 目录有未识别的数据。")
    return matches


def _part_data(item: _Part, limit: int):
    if len(item.prefix) + item.size > limit:
        raise ValueError("此 VPK 资源太大。")
    data = item.prefix
    if item.size:
        if item.archive == 0x7fff:
            path, offset, end = item.vpk, item.start + item.offset, item.end
        else:
            n = item.vpk.name
            if not n.lower().endswith("_dir.vpk") or not 0 <= item.archive <= 999:
                raise ValueError("未知的 VPK 分包引用。")
            path = _file(item.vpk.with_name(f"{n[:-8]}_{item.archive:03}.vpk"))
            offset, end = item.offset, path.stat().st_size
        if offset > end or item.size > end - offset:
            raise ValueError("VPK 资源超出分包范围。")
        with _open(path) as f:
            f.seek(offset)
            tail = f.read(item.size)
        if len(tail) != item.size:
            raise ValueError("VPK 资源已截断。")
        data += tail
    if (zlib.crc32(data) & 0xffffffff) != item.checksum:
        raise ValueError("VPK 资源校验失败；原包不会被修改。")
    return data


def _text(raw):
    if raw.startswith(b"\xef\xbb\xbf"):
        return raw[3:].decode("utf-8"), "utf-8", raw[:3]
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        enc = "utf-16-le" if raw[:2] == b"\xff\xfe" else "utf-16-be"
        return raw[2:].decode(enc), enc, raw[:2]
    for enc in ("utf-8", "gb18030", "cp1252"):
        try:
            return raw.decode(enc), enc, b""
        except UnicodeDecodeError:
            pass
    raise ValueError("无法无损读取文本编码。")


_TOKEN = re.compile(r'(?P<ws>\s+)|(?P<comment>//[^\r\n]*)|(?P<brace>[{}])|'
                    r'"(?P<quoted>(?:[^"\r\n]|(?<=\\)")*)"|(?P<word>[^\s"{}]+)')


def _flat(raw, root_name):
    s, enc, bom = _text(raw)
    stream = []
    pos = 0
    for m in _TOKEN.finditer(s):
        if m.start() != pos:
            raise ValueError("不支持此 KeyValues 语法。")
        pos = m.end()
        if m.lastgroup in ("ws", "comment"):
            continue
        group = m.lastgroup
        stream.append((m.group(group), m.start(group), m.end(group), group))
    if (pos != len(s) or "\0" in s or len(stream) < 3 or len(stream) % 2 == 0
            or stream[0][0].casefold() != root_name or stream[1][0] != "{"
            or stream[-1][0] != "}" or any(t[3] == "brace" for t in stream[2:-1])):
        raise ValueError("不是受支持的单层 KeyValues 文件。")
    return s, enc, bom, list(zip(stream[2:-1:2], stream[3:-1:2]))


def _key(s):
    t = s.replace("\\\\", "\\").replace("\\", "/").casefold()
    parts = t.split("/")
    if (len(parts) not in (1, 2) or (len(parts) == 2 and parts[0] != "workshop")
            or any(x in ("", ".", "..") or ":" in x or "\0" in x for x in parts)):
        return None
    return t


def _switches(raw):
    s, enc, bom, rows = _flat(raw, "addonlist")
    found = {}
    for key, val in rows:
        k = _key(key[0])
        if k is None:
            continue
        found[k] = val if k not in found and val[0] in ("0", "1") else None
    return s, enc, bom, found


def _metadata(raw):
    # Flat pairs are normal; unsupported files retain a useful filename fallback.
    _, _, _, fields = _flat(raw, "addoninfo")
    result = {}
    for k, v in fields:
        if k[0].lower() in ("addontitle", "addonauthor"):
            t = "".join(" " if ord(c) < 32 else c for c in v[0]).strip()
            result[k[0].lower()] = t[:200]
    return result


def _has_vpk_header(path):
    # A file extension alone is not enough to offer an enable action.
    try:
        with _open(path) as stream:
            head = stream.read(28)
            total = os.fstat(stream.fileno()).st_size
        if len(head) < 12:
            return False
        magic, version, n = struct.unpack_from("<III", head)
        start = 12 if version == 1 else 28
        return (magic == 0x55aa1234 and version in (1, 2) and n >= 1
                and len(head) >= start and start+n <= total
                and (version == 1 or start+n+sum(struct.unpack_from("<4I", head, 12)) <= total))
    except (OSError, ValueError):
        return False


def _mod_path(game, supplied):
    p = _checked(supplied)
    addons = _dir(game / "addons")
    if p.parent not in (addons, addons / "workshop") or p.suffix.casefold() != ".vpk":
        raise ValueError("只允许选择本地 addons 或其 workshop 中的 VPK。")
    if not _has_vpk_header(_file(p)):
        raise ValueError("此文件没有可识别的 VPK 文件头，仅支持查看。")
    return p, _key(p.relative_to(addons).as_posix())


def _switch_file_writable(path):
    s = path.stat()
    return (s.st_nlink == 1 and bool(s.st_mode & 0o222) and os.access(path, os.W_OK)
            and not (getattr(s, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_READONLY))


@contextlib.contextmanager
def _addonlist_lock(game):
    """Fail fast if another instance is editing this install, including across a restore.

    Windows uses a kernel mutex keyed by the *directory* identity, not the config's
    replaceable inode. Handles vanish on process exit; an abandoned mutex is ours
    only after a successful wait, followed by a fresh read. No stale lockfile is
    deleted on guesswork. POSIX uses the same stable directory's advisory lock.
    These coordinate Akuma instances, not the game; close the game before writing.
    """
    busy = "另一个 Akuma 实例正在修改这个游戏的模组清单。没有改动，请稍后重试。"
    if os.name != "nt":
        import fcntl
        fd = os.open(game, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
        try:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as e:
                raise ValueError(busy) from e
            yield
        finally:
            os.close(fd)
        return

    import ctypes
    from ctypes import wintypes
    api = ctypes.WinDLL("kernel32", use_last_error=True)
    create, wait = api.CreateMutexW, api.WaitForSingleObject
    release, close = api.ReleaseMutex, api.CloseHandle
    create.argtypes = (wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR)
    create.restype = wintypes.HANDLE
    wait.argtypes = (wintypes.HANDLE, wintypes.DWORD)
    wait.restype = wintypes.DWORD
    for func in (release, close):
        func.argtypes = (wintypes.HANDLE,)
        func.restype = wintypes.BOOL
    st = game.stat()
    key = (f"{st.st_dev:x}:{st.st_ino:x}" if st.st_ino else os.path.normcase(os.path.realpath(game)))
    name = "Global\\AkumaIndependent.AddonList.v1." + _digest(key.encode("utf-8", "surrogatepass"))
    handle = create(None, False, name)
    if not handle:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        state = wait(handle, 0)
        if state == 0x102:  # WAIT_TIMEOUT
            raise ValueError(busy)
        if state not in (0, 0x80):  # WAIT_OBJECT_0 / WAIT_ABANDONED
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            yield
        finally:
            if not release(handle):
                raise ctypes.WinError(ctypes.get_last_error())
    finally:
        close(handle)



# Listing is read-only. Budgets are per refresh, not stored on disk or in Steam.
# Directory tables (which may have modest inline preload bytes) are read once;
# payloads are never opened for classification, including in numbered volumes.
_INDEX_SCAN_LIMIT = 4 * 1024 * 1024
_INDEX_REFRESH_LIMIT = 96 * 1024 * 1024
_PATHS_PER_VPK = 12000
_PATHS_PER_FOLDER = 3072
_PATHS_PER_REFRESH = 250000
_LOOSE_PER_REFRESH = 30000
_MAX_DEPTH = 12
_MAX_PART_STATS = 32
_PARTIAL = "已达到扫描上限，只列出已查到的资源"
_UNSAFE = "已忽略不安全或无法解码的资源路径"
_BAD_RANGE = "已忽略越界、缺少分包或无法验证的资源"
_BAD_INDEX = "VPK 索引无效、过大或不可读，未分类"


class _RefreshBudget:
    def __init__(self):
        self.index_bytes = _INDEX_REFRESH_LIMIT
        self.paths = _PATHS_PER_REFRESH
        self.loose = _LOOSE_PER_REFRESH


class _IndexBudgetReached(ValueError):
    pass


class _IndexScan:
    def __init__(self, path, budget, evidence):
        self.path = path
        self.budget = budget
        self.evidence = evidence
        self.left = _PATHS_PER_VPK
        self.ends = {}

    def reserve(self, n):
        if n > self.budget.index_bytes:
            raise _IndexBudgetReached()
        self.budget.index_bytes -= n

    def _span_ok(self, arc, off, length, start, end):
        if not length:
            return True  # all file bytes are in the structurally checked preload
        if arc == 0x7fff:
            return off + length <= end - start
        if not self.path.name.lower().endswith("_dir.vpk") or arc > 999:
            return False
        if arc not in self.ends:
            if len(self.ends) >= _MAX_PART_STATS:
                return False
            # Use only an index-derived three-digit number, never member names.
            p = self.path.with_name(f"{self.path.name[:-8]}_{arc:03}.vpk")
            try:
                self.ends[arc] = _file(p).stat().st_size
            except (OSError, ValueError):
                self.ends[arc] = -1
        return off + length <= self.ends[arc]

    def visit(self, ext, folder, name, arc, off, length, pre, start, end):
        # Returning False drops the observer but the normal metadata parser
        # still validates the rest of this bounded tree before any rows escape.
        if self.left <= 0 or self.budget.paths <= 0:
            self.evidence.notes.add(_PARTIAL)
            return False
        self.left -= 1
        self.budget.paths -= 1
        if not (pre or length):
            return True  # empty placeholders do not establish a resource
        rel = classify.vpk_name(ext, folder, name)
        if rel is None:
            self.evidence.notes.add(_UNSAFE)
            return True
        label = classify._category(rel)  # vpk_name already validated the path
        if label:
            if self._span_ok(arc, off, length, start, end):
                self.evidence.add(label, rel)
            else:
                self.evidence.notes.add(_BAD_RANGE)
        return True


def _read_local_vpk(path, budget, evidence):
    scan = _IndexScan(path, budget, evidence)
    try:
        hit = _entries(path, lambda e, d, n: e.lower() == b"txt" and d == b" " and
                       n.lower() == b"addoninfo", _INDEX_SCAN_LIMIT, observer=scan)
    except _IndexBudgetReached:
        evidence.notes.add("本次扫描的 VPK 索引总量已达上限，未读取此包")
    except (OSError, ValueError):
        # Don't publish evidence tentatively seen before a malformed end marker.
        evidence.paths.clear()
        evidence.notes.clear()
        evidence.notes.add(_BAD_INDEX)
    else:
        if "addoninfo.txt" in hit:
            try:
                return _metadata(_part_data(hit["addoninfo.txt"], 131072)), True
            except (OSError, ValueError):
                pass  # an unreadable optional title is not a bad asset directory
        return None, True
    return None, _has_vpk_header(path)


def _folder_labels(base, budget, evidence):
    # Traverse only known game-asset roots of this one loose add-on. Never read a
    # model, sound, script, etc.; only visit directory entries and regular-file sizes.
    pending = deque([(base, "", 0)])
    left = _PATHS_PER_FOLDER
    while pending:
        parent, prefix, depth = pending.popleft()
        try:
            with os.scandir(_dir(parent)) as entries:
                for item in entries:
                    if left <= 0 or budget.loose <= 0 or budget.paths <= 0:
                        evidence.notes.add(_PARTIAL)
                        return
                    left -= 1
                    budget.loose -= 1
                    budget.paths -= 1
                    if not prefix and item.name.lower() not in classify.ROOTS:
                        continue
                    rel = prefix + item.name
                    if not classify.safe_relative(rel):
                        evidence.notes.add(_UNSAFE)
                        continue
                    try:
                        meta = item.stat(follow_symlinks=False)
                        if (stat.S_ISLNK(meta.st_mode) or getattr(meta, "st_file_attributes", 0)
                                & stat.FILE_ATTRIBUTE_REPARSE_POINT):
                            evidence.notes.add("已跳过链接或目录联接")
                            continue
                        if stat.S_ISDIR(meta.st_mode):
                            if depth + 1 >= _MAX_DEPTH:
                                evidence.notes.add(_PARTIAL)
                            else:
                                pending.append((Path(item.path), rel + "/", depth + 1))
                        elif stat.S_ISREG(meta.st_mode) and meta.st_size:
                            label = classify._category(rel)
                            if label:
                                evidence.add(label, rel)
                    except (ValueError, OSError):
                        evidence.notes.add("部分资源目录不可读")
        except (ValueError, OSError):
            evidence.notes.add("部分资源目录不可读")



@_volume_scope()
def list_mods(game_dir: str) -> list[dict]:
    """A missing or ambiguous saved switch is None, never implicitly enabled."""
    game = _game(game_dir)
    try:
        addons = _dir(game / "addons")
    except FileNotFoundError:
        return []
    try:
        config = _file(game / "addonlist.txt")
        states = _switches(_read(config, _LIST_LIMIT))[3]
        writable = _switch_file_writable(config)
    except (OSError, ValueError):
        states, writable = {}, False
    result = []
    budget = _RefreshBudget()
    for parent, source in ((addons, "local"), (addons / "workshop", "workshop")):
        try:
            listing = _dir(parent).iterdir()
            for i, path in enumerate(listing):
                if i >= 20000:
                    raise ValueError("模组文件过多，请缩小范围。")
                try:
                    path = _checked(path)
                    info = None
                    evidence = classify.Evidence()
                    mode = _literal_stat(path).st_mode
                    is_vpk = path.suffix.lower() == ".vpk" and stat.S_ISREG(mode)
                    recognized = False
                    if is_vpk:
                        partname = re.fullmatch(r"(.+)_[0-9]{3}\.vpk", path.name, re.I)
                        if partname:
                            try:
                                _file(parent / (partname[1] + "_dir.vpk"))
                            except FileNotFoundError:
                                pass  # numbered but standalone: validate its own VPK header
                            else:
                                continue  # index owns its numbered volumes
                            # An unsafe/non-regular companion rejects this candidate via
                            # the per-entry handler rather than probing its link target.
                        info, recognized = _read_local_vpk(path, budget, evidence)
                    elif source == "local" and stat.S_ISDIR(mode) and path.name.casefold() != "workshop":
                        metadata = _file(path / "addoninfo.txt")
                        try:
                            info = _metadata(_read(metadata, 131072))
                        except (OSError, ValueError):
                            # The folder still has an ordinary add-on manifest; leave its
                            # title at the filename rather than hiding valid asset paths.
                            pass
                        _folder_labels(path, budget, evidence)
                    else:
                        continue
                    key = _key(path.relative_to(addons).as_posix())
                    t = states.get(key)
                    info = info or {}
                    result.append({"path": str(path), "name": info.get("addontitle") or path.stem,
                                   "author": info.get("addonauthor", ""), "source": source,
                                   "key": key, "enabled": None if t is None else t[0] == "1",
                                   "kind": "vpk" if is_vpk else "folder",
                                   "actionable": bool(recognized and t is not None and writable),
                                   **evidence.fields()})
                except (OSError, ValueError):
                    continue
        except (FileNotFoundError, PermissionError):
            continue
        except ValueError:
            if source == "workshop":
                continue
            raise
    return sorted(result, key=lambda x: (x["name"].casefold(), x["path"].casefold()))


def _edit_switch(raw, key, new_value):
    if type(new_value) is not bool or key is None:
        raise ValueError("状态必须为启用或停用。")
    s, enc, bom, states = _switches(raw)
    value = states.get(key)
    if value is None:
        raise ValueError("addonlist.txt 中没有此模组唯一的 0/1 记录；请先在游戏内设置。")
    if (value[0] == "1") == new_value:
        raise ValueError("模组已经处于所选状态。")
    return bom + (s[:value[1]] + str(int(new_value)) + s[value[2]:]).encode(enc)


def set_mod_enabled(game_dir, mod_path, enabled: bool, backup_dir) -> str:
    """Call only after user confirmation, with the game closed. Only one digit changes."""
    game = _game(game_dir)
    with _addonlist_lock(game):
        _, key = _mod_path(game, mod_path)
        config = _file(game / "addonlist.txt")
        if not _switch_file_writable(config):
            raise ValueError("模组清单只读或存在硬链接，没有改动。")
        old = _read(config, _LIST_LIMIT)
        new = _edit_switch(old, key, enabled)
        b = _make_backup(backup_dir, game, "mods")
        _save_new(b / "before.txt", old)
        ref = _record(b, {"type":"akuma-mods-1", "game":str(game), "key":key,
                          "enabled":enabled, "before":_digest(old), "after":_digest(new)})
        _atomic(config, new, old, _LIST_LIMIT)
        return ref


def restore_mod_backup(backup_ref, game_dir):
    """Restore only if both snapshots differ by the authorized, still-current switch."""
    game = _game(game_dir)
    with _addonlist_lock(game):
        config = _file(game / "addonlist.txt")
        if not _switch_file_writable(config):
            raise ValueError("模组清单只读或存在硬链接，没有改动。")
        b, meta = _load_record(backup_ref, "mods", game)
        key, enabled = meta.get("key"), meta.get("enabled")
        if not isinstance(key, str) or _key(key) != key or type(enabled) is not bool:
            raise ValueError("模组备份信息无效。")
        before = _read(b / "before.txt", _LIST_LIMIT)
        expected = _edit_switch(before, key, enabled)
        if _digest(before) != meta.get("before") or _digest(expected) != meta.get("after"):
            raise ValueError("备份校验失败。")
        _atomic(config, before, expected, _LIST_LIMIT)

