"""Portable preferences. Importing or reading this module never creates a directory."""
from __future__ import annotations

import json
import os
import struct
import sys
import tempfile
from dataclasses import asdict, dataclass, field
from pathlib import Path


def data_dir() -> Path:
    if getattr(sys, "frozen", False):
        root = Path(sys.executable).absolute().parent
    elif Path(sys.argv[0]).suffix.lower() in {".pyz", ".pyzw"}:
        root = Path(sys.argv[0]).absolute().parent
    else:
        root = Path(__file__).resolve().parent.parent
    return root / "user-data"


@dataclass
class Preferences:
    game_dir: str = ""
    wallpaper: str = ""
    favorites: list[str] = field(default_factory=list)
    keywords: str = "RPG，挂机，刷级"
    min_players: str = ""
    max_players: str = ""


def load_preferences(root: Path) -> tuple[Preferences, str]:
    path = root / "settings.json"
    try:
        with path.open("rb") as fh:
            raw = fh.read(48 * 1024 + 1)
        if len(raw) > 48 * 1024:
            raise ValueError("设置文件太大")
        data = json.loads(raw.decode("utf-8"))
        if not isinstance(data, dict):
            raise ValueError("设置格式不正确")
        prefs = Preferences()
        for k in ("game_dir", "wallpaper", "keywords", "min_players", "max_players"):
            val = data.get(k)
            if isinstance(val, str) and len(val) <= 4096:
                setattr(prefs, k, val)
        fav = data.get("favorites")
        if isinstance(fav, list):
            prefs.favorites = list(dict.fromkeys(s for s in fav[:128] if isinstance(s, str) and 0 < len(s) <= 255))
        return prefs, ""
    except FileNotFoundError:
        return Preferences(), ""
    except (OSError, ValueError, RecursionError):
        return Preferences(), "设置未能读取，已临时使用默认值。"


def save_preferences(root: Path, prefs: Preferences) -> None:
    root.mkdir(parents=True, exist_ok=True)
    f = tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=root, prefix=".prefs-", suffix=".tmp", delete=False)
    try:
        with f:
            json.dump({"version": 1, **asdict(prefs)}, f, ensure_ascii=False, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.replace(f.name, root / "settings.json")
    finally:
        Path(f.name).unlink(missing_ok=True)


def _notice_path(root: Path) -> Path:
    """Never follow a redirected profile/marker to remember an informational dialog."""
    import stat
    profile = Path(root).absolute()
    if str(profile).startswith(("\\\\","//")) or ".." in profile.parts:
        raise OSError("使用须知标记只保存到本机配置目录。")
    for item in (*reversed(profile.parents), profile):
        try:
            info = item.lstat()
        except FileNotFoundError:
            continue
        if (not stat.S_ISDIR(info.st_mode) or stat.S_ISLNK(info.st_mode) or
                getattr(info,"st_file_attributes",0) & getattr(stat,"FILE_ATTRIBUTE_REPARSE_POINT",0)):
            raise OSError("不能通过链接保存使用须知标记。")
    marker = profile / "notice-version.txt"
    try:
        info = marker.lstat()
    except FileNotFoundError:
        return marker
    if (not stat.S_ISREG(info.st_mode) or stat.S_ISLNK(info.st_mode) or
            getattr(info,"st_file_attributes",0) & getattr(stat,"FILE_ATTRIBUTE_REPARSE_POINT",0)):
        raise OSError("使用须知标记不是普通文件。")
    return marker


def read_notice_revision(root: Path) -> str:
    import re
    try:
        with _notice_path(root).open("rb") as f:
            blob = f.read(66)
        if len(blob) > 65:
            return ""
        revision = blob.decode("ascii").strip()
        return revision if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,47}", revision) else ""
    except (OSError, UnicodeError):
        return ""


def write_notice_revision(root: Path, revision: str) -> None:
    """Persist only the revision, never parse, copy or replace general settings."""
    import re
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,47}", revision):
        raise ValueError("无效的使用须知版本。")
    path = _notice_path(root)
    path.parent.mkdir(parents=True,exist_ok=True)
    path = _notice_path(root)
    f = tempfile.NamedTemporaryFile(mode="wb", dir=path.parent, prefix=".notice-", suffix=".tmp", delete=False)
    try:
        with f:
            f.write(revision.encode("ascii") + bytes([10]))
            f.flush()
            os.fsync(f.fileno())
        os.replace(f.name,path)
    finally:
        Path(f.name).unlink(missing_ok=True)


def read_wallpaper(path: str) -> tuple[bytes, int, int]:
    """Validate a local non-redirected file and decode exactly these bounded bytes."""
    import stat
    p = Path(path)
    if not p.is_absolute() or str(p).startswith(("\\\\", "//")) or ".." in p.parts:
        raise ValueError("请选择本机绝对路径下的 PNG。")
    if os.name == "nt":
        import ctypes
        if ctypes.windll.kernel32.GetDriveTypeW(str(p.anchor)) == 4:
            raise ValueError("不自动读取映射网络驱动器上的壁纸。")
    for item in (*reversed(p.parents), p):
        mode = item.lstat()
        if stat.S_ISLNK(mode.st_mode) or getattr(mode, "st_file_attributes", 0) & getattr(stat,"FILE_ATTRIBUTE_REPARSE_POINT",0):
            raise ValueError("请选择真实本机文件，不跟随符号链接或目录联接。")
    if not p.is_file() or p.stat().st_size > 16 * 1024 * 1024:
        raise ValueError("请选择 16 MiB 以内的 PNG 文件。")
    with p.open("rb") as f:
        data = f.read(16 * 1024 * 1024 + 1)
    header = data[:24]
    if len(data) > 16 * 1024 * 1024 or len(header) != 24 or header[:16] != b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR":
        raise ValueError("只接受不超过限制的 PNG 图片（校验文件头，不仅看扩展名）。")
    w, h = struct.unpack(">II", header[16:])
    if not (0 < w <= 8192 and 0 < h <= 8192 and w * h <= 12_000_000):
        raise ValueError("图片过大或损坏：最多 1200 万像素，单边不超过 8192。")
    return data, w, h


def wallpaper_info(path: str) -> tuple[int, int]:
    _, w, h = read_wallpaper(path)
    return w, h
