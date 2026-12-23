"""Akuma's local-only resource labels. These are not Steam Workshop tags.

A label describes a resource at a conventional in-game path, not an add-on's
purpose, compatibility, authenticity, or the name its author gave it. This
module doesn't read files, contact a service, or execute any add-on content.

Resource conventions: Valve's L4D2 Campaign Add-on Tutorial, and the authors'
Steam technical guides 2225904754 (characters), 2712310851 (models),
3012075240 (HUD), 2195505088 (modes), 277235199 (audio).
"""
from __future__ import annotations

import re

UNKNOWN = "未识别"
ROOTS = frozenset(("maps", "missions", "models", "materials", "particles",
                   "sound", "scripts", "resource", "modes", "cfg", "media"))
_INVALID = re.compile(r'[\\:*?"<>|\x00-\x1f\x7f-\x9f\u061c\u200b-\u200f'
                      r'\u202a-\u202e\u2060-\u206f\ud800-\udfff\ufeff]')
_RESERVED = re.compile(r"(?:con|prn|aux|nul|conin\$|conout\$|(?:com|lpt)[1-9¹²³])(?:\.|$)", re.I)
_MODEL_EXT = {"mdl", "vvd", "vtx", "phy", "ani"}
_MATERIAL_EXT = {"vtf", "vmt"}
_SURVIVORS = dict(namvet="比尔", biker="弗朗西斯", manager="路易斯", teenangst="佐伊",
                  coach="教练", mechanic="艾利斯", gambler="尼克", producer="罗谢尔")
_INFECTED = dict(boomer="Boomer", boomette="Boomer", charger="Charger", hunter="Hunter",
                 jockey="Jockey", smoker="Smoker", spitter="Spitter", hulk="Tank", tank="Tank",
                 witch="Witch")
_GROUPS = ("地图", "角色", "感染者", "武器", "物品", "声音", "界面", "脚本", "特效", "模型", "材质", "媒体")
_RANK = {key: i for i, key in enumerate(_GROUPS)}
_ITEM_MODELS = {
    "急救包": {"medkit", "first_aid_kit", "firstaidkit"},
    "止痛药": {"pills", "painpills", "pain_pills"},
    "肾上腺素": {"adrenaline"},
    "电击器": {"defibrillator"},
}
_WEAPON_MODELS = {
    "手枪": {"pistola", "dual_pistola", "pistol", "pistol_a", "pistol_b", "pistol_a_dual",
           "pistol_magnum", "desert_eagle"},
    "步枪": {"rifle", "rifle_m16a2", "rifle_ak47", "rifle_sg552", "desert_rifle", "rifle_desert"},
    "霰弹枪": {"shotgun", "pumpshotgun", "pumpshotgun_a", "shotgun_chrome",
             "autoshotgun", "autoshot_m4super", "shotgun_spas"},
    "冲锋枪": {"smg", "silenced_smg", "smg_uzi", "smg_a", "smg_mp5", "smg_silenced"},
    "狙击枪": {"huntingrifle", "hunting_rifle", "sniper_mini14", "sniper_military",
             "sniper_awp", "sniper_scout"},
    "重型武器": {"m60", "rifle_m60", "grenade_launcher"},
    "投掷物": {"molotov", "pipebomb", "pipe_bomb", "vomitjar", "bile_flask"},
    "近战": {"knife_t", "chainsaw", "fireaxe", "katana", "machete", "crowbar", "frying_pan",
           "golfclub", "electric_guitar", "tonfa", "baseball_bat", "cricket_bat", "shovel", "pitchfork"},
}
_MODEL_NAMES = {v: "物品 · " + label for label, names in _ITEM_MODELS.items() for v in names}
_MODEL_NAMES.update({v: "武器 · " + label + "模型" for label, names in _WEAPON_MODELS.items() for v in names})
_LANG = re.compile(r"(?:closecaption|left4dead2|l4d360ui|gameui)_(?:schinese|tchinese|english|"
                   r"brazilian|bulgarian|czech|danish|dutch|finnish|french|german|greek|"
                   r"hungarian|italian|japanese|korean|koreana|latam|norwegian|polish|"
                   r"portuguese|romanian|russian|spanish|swedish|thai|turkish|ukrainian|vietnamese)")


def safe_relative(path: str) -> bool:
    """Only a short displayable relative asset path, never a host filesystem path."""
    if not isinstance(path, str) or not 1 <= len(path) <= 512 or _INVALID.search(path):
        return False
    return all(part and part not in (".", "..") and len(part) <= 255 and
               not part.endswith((" ", ".")) and not _RESERVED.match(part)
               for part in path.split("/"))


def vpk_name(ext: bytes, folder: bytes, name: bytes) -> str | None:
    # VPK has distinct extension, directory and basename fields; a slash in the
    # basename is NOT a directory, even if joining first would look harmless.
    if (not ext or not name or name.endswith((b".", b" ")) or
            len(ext) + len(folder) + len(name) > 510 or
            b"/" in ext or b"/" in name):
        return None
    raw = (b"" if folder == b" " else folder + b"/") + name + (b"" if ext == b" " else b"." + ext)
    try:
        path = raw.decode("utf-8")
    except UnicodeDecodeError:
        try:
            path = raw.decode("gb18030")
        except UnicodeDecodeError:
            return None
    return path if safe_relative(path) else None


def _model(parts, stem):
    if parts[:2] == ["models", "survivors"]:
        if len(parts) == 3 and stem.startswith("survivor_"):
            role = stem.removeprefix("survivor_").removesuffix("_light")
            if role in _SURVIVORS:
                return "角色 · " + _SURVIVORS[role]
        return "角色 · 幸存者资源"
    if parts[:2] == ["models", "infected"]:
        if len(parts) == 3:
            alias = stem.removesuffix("_l4d1").removesuffix("_dlc3").removesuffix("_bride")
            if alias in _INFECTED:
                return "感染者 · " + _INFECTED[alias]
            if stem.startswith(("common_", "uncommon_")):
                return "感染者 · 普通感染者"
        return "感染者 · 其他模型"
    if parts[:3] == ["models", "weapons", "arms"]:
        return "角色 · 第一人称手臂"
    if (parts[:-1] in (["models", "v_models"], ["models", "w_models", "weapons"],
                        ["models", "weapons"], ["models", "weapons", "melee"])):
        name = stem[2:] if stem.startswith(("v_", "w_")) else ""
        name = name.removeprefix("eq_")
        if name in _MODEL_NAMES:
            return _MODEL_NAMES[name]
        if parts[1] == "v_models":
            return "模型 · 第一人称模型"
        return "模型 · 武器与物品"
    return "模型 · 其他模型"


def category(path: str) -> str | None:
    """The one most specific label established by this asset path, never its payload."""
    if not safe_relative(path):
        return None
    return _category(path)


def _category(path: str) -> str | None:
    p = path.lower().split("/")
    if len(p) < 2 or p[0] not in ROOTS:
        return None
    stem, dot, ext = p[-1].rpartition(".")
    if not dot or not stem:
        return None
    root, sub = p[0], p[1]
    if root == "maps" and len(p) == 2:
        if ext == "txt" and stem.endswith("_level_sounds"):
            return "声音 · 关卡声音定义"
        return {"bsp": "地图 · 关卡", "nav": "地图 · 导航网格"}.get(ext)
    if root == "missions" and len(p) == 2 and ext == "txt":
        return "地图 · 战役清单"
    if root == "models" and ext in _MODEL_EXT:
        # Ignore only actual compiled-model sidecar suffixes, not arbitrary
        # words after a dot that happen to follow a real character name.
        if ext == "vtx":
            for suffix in (".dx90", ".dx80", ".sw"):
                stem = stem.removesuffix(suffix)
        return _model(p, stem)
    if root == "materials" and ext in _MATERIAL_EXT:
        if sub == "vgui":
            if p[2:3] == ["hud"]:
                return "界面 · HUD 图像"
            if p[2:3] == ["maps"]:
                return "界面 · 地图图片"
            return "界面 · 界面图像"
        if sub == "hud":
            return "界面 · HUD 图像"
        if sub == "console":
            return "界面 · 背景材质"
        if p[:3] == ["materials", "models", "survivors"] and len(p) >= 4:
            return "角色 · " + _SURVIVORS.get(p[3], "幸存者资源")
        if p[:3] == ["materials", "models", "infected"]:
            return "感染者 · 感染者材质"
        if p[:3] == ["materials", "models", "weapons"]:
            return "材质 · 武器与物品"
        if sub in ("particle", "particles", "effects", "sprites"):
            return "特效 · 效果材质"
        return "材质 · 模型材质" if sub == "models" else "材质 · 其他材质"
    if root == "particles" and ext == "pcf":
        return "特效 · 粒子"
    if root == "sound" and ext in ("wav", "mp3"):
        if sub == "music":
            return "声音 · 音乐"
        if p[:4] == ["sound", "player", "survivor", "voice"]:
            return "声音 · 幸存者语音"
        if (len(p) >= 5 and p[:2] == ["sound", "player"] and p[2] in _INFECTED
                and p[3] == "voice"):
            return "声音 · 特感语音"
        if p[:3] == ["sound", "player", "footsteps"]:
            return "声音 · 脚步声"
        if sub == "items" or p[:3] == ["sound", "player", "items"]:
            return "声音 · 物品音效"
        if sub == "weapons":
            return "声音 · 武器音效"
        if sub == "ambient":
            return "声音 · 环境音"
        if sub in ("ui", "buttons"):
            return "声音 · 界面音效"
        return "声音 · 其他音频"
    if root == "resource":
        if sub == "ui" and ext == "res":
            return "界面 · HUD 布局" if p[2:3] == ["hud"] else "界面 · 面板布局"
        if len(p) == 2 and ext == "res" and stem in ("clientscheme", "chatscheme", "l4d360uischeme"):
            return "界面 · 字体与样式"
        if len(p) == 2 and ext in ("txt", "dat") and _LANG.fullmatch(stem):
            return "界面 · 本地化文本"
    if root == "scripts":
        if p[1] == "vscripts" and ext in ("nut", "nuc"):
            return "脚本 · VScript"
        if ext == "txt" and p[1] == "melee":
            return "脚本 · 近战参数"
        if ext == "txt" and len(p) == 2 and stem.startswith("weapon_"):
            return "脚本 · 武器参数"
        if len(p) == 2:
            if p[-1] == "hudlayout.res" or ext == "txt" and stem.startswith("hudanimations"):
                return "界面 · HUD 布局"
            if ext == "txt" and stem.startswith(("game_sounds", "level_sounds", "soundscapes")):
                return "声音 · 声音定义"
    if root == "cfg" and ext == "cfg":
        return "脚本 · 配置"
    if root == "modes" and len(p) == 2 and ext == "txt":
        return "脚本 · 模式定义"
    if root == "media" and ext == "bik":
        return "媒体 · 游戏视频"
    return None


class Evidence:
    """Keep one bounded, deterministic, relative example for each distinct label."""

    def __init__(self):
        self.paths: dict[str, str] = {}
        self.notes: set[str] = set()

    def add(self, label: str, path: str):
        old = self.paths.get(label)
        if old is None or (len(path), path.casefold(), path) < (len(old), old.casefold(), old):
            self.paths[label] = path

    def fields(self):
        labels = sorted(self.paths, key=lambda k: (_RANK.get(k.split(" · ", 1)[0], 99), k))
        return {"categories": labels or [UNKNOWN],
                "category_evidence": {k: self.paths[k] for k in labels},
                "classification_note": "；".join(sorted(self.notes))}
