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
        root = Path(__file__).absolute().parent.parent
    return root / "user-data"


@dataclass
class Preferences:
    game_dir: str = ""
    wallpaper: str = ""
    favorites: list[str] = field(default_factory=list)
    keywords: str = "RPG，挂机，刷级"
    min_players: str = ""
    max_players: str = ""


def _local_drive(path: Path) -> bool:
    if os.name != "nt":
        return True
    import ctypes
    # Do not stat an unclassified or missing drive, or a mapped network share.
    return ctypes.windll.kernel32.GetDriveTypeW(str(path.anchor)) in {2, 3, 5, 6}


def _profile_path(root: Path, name: str) -> Path:
    """Check the local volume first, then each path component without following links."""
    import stat
    if name not in {"settings.json", "notice-version.txt"}:
        raise ValueError("不支持的配置文件。")
    raw = Path(root)
    if str(raw).startswith(("\\\\", "//")) or ".." in raw.parts:
        raise OSError("设置和须知标记只能使用本地目录。")
    profile = raw.absolute()
    if str(profile).startswith(("\\\\", "//")) or not _local_drive(profile):
        raise OSError("不读取网络或未知驱动器上的配置。")
    leaf = profile / name
    for item in (*reversed(profile.parents), profile, leaf):
        try:
            info = item.lstat()
        except FileNotFoundError:
            break  # a descendant of a nonexistent directory cannot be a link
        linked = stat.S_ISLNK(info.st_mode) or bool(
            getattr(info, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0))
        regular = stat.S_ISREG(info.st_mode) if item == leaf else stat.S_ISDIR(info.st_mode)
        if linked or not regular:
            raise OSError("不通过符号链接、目录联接或特殊文件读写配置。")
    return leaf


def _read_settings(path: Path) -> dict:
    with path.open("rb") as fh:
        raw = fh.read(48 * 1024 + 1)
    if len(raw) > 48 * 1024:
        raise ValueError("设置文件太大")
    data = json.loads(raw.decode("utf-8"))
    if not isinstance(data, dict):
        raise ValueError("设置格式不正确")
    return data


def load_preferences(root: Path) -> tuple[Preferences, str]:
    try:
        data = _read_settings(_profile_path(root, "settings.json"))
        prefs = Preferences()
        for key in ("game_dir", "wallpaper", "keywords", "min_players", "max_players"):
            value = data.get(key)
            if isinstance(value, str) and len(value) <= 4096:
                setattr(prefs, key, value)
        fav = data.get("favorites")
        if isinstance(fav, list):
            prefs.favorites = list(dict.fromkeys(s for s in fav[:128] if isinstance(s, str) and 0 < len(s) <= 255))
        return prefs, ""
    except FileNotFoundError:
        return Preferences(), ""
    except (OSError, ValueError, RecursionError):
        return Preferences(), "设置未能读取，已临时使用默认值；原文件不会被覆盖。"


def save_preferences(root: Path, prefs: Preferences) -> None:
    path = _profile_path(root, "settings.json")
    path.parent.mkdir(parents=True, exist_ok=True)
    path = _profile_path(root, "settings.json")
    try:
        prior = _read_settings(path)
    except FileNotFoundError:
        prior = {}
    except (ValueError, RecursionError) as exc:
        raise OSError("原设置无法读取，未覆盖；请先备份并检查设置文件。") from exc
    content = json.dumps({**prior, "version": 1, **asdict(prefs)}, ensure_ascii=False, indent=2)
    if len(content.encode("utf-8")) > 48 * 1024:
        raise OSError("保存后将超过设置容量，原文件未改动。")
    f = tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, prefix=".prefs-", suffix=".tmp", delete=False)
    try:
        with f:
            f.write(content)
            f.flush()
            os.fsync(f.fileno())
        os.replace(f.name, _profile_path(root, "settings.json"))
    finally:
        Path(f.name).unlink(missing_ok=True)


def read_notice_revision(root: Path) -> str:
    import re
    try:
        with _profile_path(root, "notice-version.txt").open("rb") as f:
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
    path = _profile_path(root, "notice-version.txt")
    path.parent.mkdir(parents=True,exist_ok=True)
    path = _profile_path(root, "notice-version.txt")
    f = tempfile.NamedTemporaryFile(mode="wb", dir=path.parent, prefix=".notice-", suffix=".tmp", delete=False)
    try:
        with f:
            f.write(revision.encode("ascii") + bytes([10]))
            f.flush()
            os.fsync(f.fileno())
        os.replace(f.name, _profile_path(root, "notice-version.txt"))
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
