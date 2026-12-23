"""Preview 256x128 chapter textures actually present in L4D2, and install a separate,
one-texture add-on. Shipped/third-party packages and materials are never rewritten.

Layout: developer.valvesoftware.com/wiki/L4D2_Campaign_Add-on_Tutorial
VTF: ValveSoftware/source-sdk-2013 public/vtf/vtf.h and public/bitmap/imageformat.h
PNG: www.w3.org/TR/png-3/ ; BC1/2/3: Microsoft's Direct3D block compression docs.
Only static 8-bit RGB/RGBA non-interlaced PNG is imported. No external decoder/tools.
"""
from __future__ import annotations

import contextlib
import os
import re
import struct
import zlib
from functools import lru_cache
from pathlib import Path

from . import mods as fs

W, H = 256, 128
_FOLDER = "materials/vgui/maps"
_ID = re.compile(r"[a-z0-9][a-z0-9_-]{0,95}\Z", re.ASCII)
_LIMIT = 2 * 1024 * 1024
_BPP = {0: 4, 1: 4, 2: 3, 3: 3, 11: 4, 12: 4, 16: 4}
_BC = {13: 8, 14: 16, 15: 16, 20: 8}


def _valid_id(s):
    if not isinstance(s, str) or not _ID.fullmatch(s):
        raise ValueError("未知的章节图片槽位。")
    return s


def _png(raw):
    if len(raw) > _LIMIT or raw[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError("请选择有效的 RGB/RGBA PNG。")
    pos, step, parts, phase = 8, 0, [], 0
    while pos + 12 <= len(raw):
        n, kind = struct.unpack_from(">I4s", raw, pos)
        if n > len(raw) - pos - 12:
            raise ValueError("PNG 数据不完整。")
        chunk = raw[pos+8:pos+8+n]
        crc = struct.unpack_from(">I", raw, pos+8+n)[0]
        if zlib.crc32(kind + chunk) != crc:
            raise ValueError("PNG 校验失败。")
        if kind == b"IHDR":
            if pos != 8 or n != 13:
                raise ValueError("PNG 文件头无效。")
            w, h, bits, color, comp, method, interlace = struct.unpack(">IIBBBBB", chunk)
            if (w, h) != (W, H):
                raise ValueError(f"章节缩略图必须为 {W}×{H} 像素，所选为 {w}×{h}。")
            if bits != 8 or color not in (2, 6) or comp or method or interlace:
                raise ValueError("请导出非交错、8 位 RGB 或 RGBA PNG。")
            step = 3 if color == 2 else 4
        elif not step:
            raise ValueError("PNG 缺少文件头。")
        elif kind == b"IDAT":
            if phase == 2:
                raise ValueError("PNG 图像块顺序无效。")
            phase = 1
            parts.append(chunk)
        elif kind == b"IEND":
            if n or pos+12 != len(raw) or not parts:
                raise ValueError("PNG 文件尾无效。")
            break
        else:
            if kind in (b"tRNS", b"acTL", b"fcTL", b"fdAT"):
                raise ValueError("请将透明色或动画转换为单帧 RGB/RGBA PNG。")
            if not (kind[0] & 32) and kind != b"PLTE":
                raise ValueError("PNG 含有未知的必要扩展。")
            if phase:
                phase = 2
        pos += n + 12
    else:
        raise ValueError("PNG 没有完整的结束块。")
    stride = W * step
    need = (stride+1)*H
    try:
        d = zlib.decompressobj()
        flat = d.decompress(b"".join(parts), need+1)
    except zlib.error as e:
        raise ValueError("PNG 像素数据损坏。") from e
    if len(flat) != need or not d.eof or d.unused_data or d.unconsumed_tail:
        raise ValueError("PNG 像素长度无效。")
    rawpix = bytearray()
    prev = bytes(stride)
    for line in range(H):
        p = line * (stride+1)
        mode = flat[p]
        if mode > 4:
            raise ValueError("PNG 包含未知的行过滤方式。")
        row = bytearray(flat[p+1:p+1+stride])
        if mode:
            for i, v in enumerate(row):
                a = row[i-step] if i >= step else 0
                b = prev[i]
                c = prev[i-step] if i >= step else 0
                if mode == 1:
                    pred = a
                elif mode == 2:
                    pred = b
                elif mode == 3:
                    pred = (a+b)//2
                else:
                    q = a+b-c
                    da, db, dc = abs(q-a), abs(q-b), abs(q-c)
                    pred = a if da <= db and da <= dc else (b if db <= dc else c)
                row[i] = (v+pred) & 255
        rawpix.extend(row)
        prev = row
    if step == 4:
        return bytes(rawpix)
    out = bytearray(b"\xff" * (4*W*H))
    for ch in range(3):
        out[ch::4] = rawpix[ch::3]
    return bytes(out)


def _surface_size(fmt, w, h):
    if fmt in _BPP:
        return w*h*_BPP[fmt]
    if fmt in _BC:
        return ((w+3)//4)*((h+3)//4)*_BC[fmt]
    raise ValueError(f"暂不支持此 VTF 像素格式 ({fmt})。")


def _vtf_layout(data):
    if len(data) < 64 or data[:4] != b"VTF\0":
        raise ValueError("不是完整的桌面版 VTF。")
    major, minor, hd, w, h, flags, frames = struct.unpack_from("<IIIHHIH", data, 4)
    fmt = struct.unpack_from("<i", data, 52)[0]
    mip = data[56]
    lowfmt = struct.unpack_from("<i", data, 57)[0]
    lw, lh = data[61:63]
    if (major != 7 or minor > 5 or hd < (80 if minor >= 2 else 64) or hd > len(data)
            or (w, h) != (W, H) or flags & 0x4000 or frames != 1 or not 1 <= mip <= 9
            or (minor >= 2 and struct.unpack_from("<H", data, 63)[0] not in (0, 1))):
        raise ValueError("仅支持 256×128 的静态、单面、二维 VTF 章节图。")
    if minor >= 3:
        n = struct.unpack_from("<I", data, 68)[0]
        if n > 32 or 80+8*n > hd:
            raise ValueError("VTF 资源目录无效。")
        offsets = [off for tag, off in struct.iter_unpack("<II", data[80:80+8*n]) if tag == 0x30]
        if len(offsets) != 1 or offsets[0] < hd:
            raise ValueError("VTF 高分辨率图像索引缺失。")
        p = offsets[0]
    else:
        if bool(lw) != bool(lh) or lw > 16 or lh > 16:
            raise ValueError("VTF 缩略图字段无效。")
        p = hd + (_surface_size(lowfmt, lw, lh) if lw else 0)
    for level in range(mip-1, 0, -1):
        p += _surface_size(fmt, max(1, w >> level), max(1, h >> level))
    n = _surface_size(fmt, w, h)
    if p+n > len(data):
        raise ValueError("VTF 像素数据已截断。")
    return fmt, p, n


def _rgb565(v):
    return ((v >> 11)*255//31, ((v >> 5) & 63)*255//63, (v & 31)*255//31)


def _pixels(data):
    fmt, p, n = _vtf_layout(data)
    pix = data[p:p+n]
    if fmt == 0:
        return pix
    out = bytearray(b"\xff" * (W*H*4))
    if fmt in _BPP:
        # Source memory layout, not the printed integer order.
        order = {1:(3,2,1,0), 2:(0,1,2), 3:(2,1,0),
                 11:(1,2,3,0), 12:(2,1,0,3), 16:(2,1,0)}[fmt]
        for channel, offset in enumerate(order):
            out[channel::4] = pix[offset::_BPP[fmt]]
        return bytes(out)
    for ix in range(0, len(pix), _BC[fmt]):
        block = pix[ix:ix+_BC[fmt]]
        e0, e1, selectors = struct.unpack_from("<HHI", block, len(block)-8)
        a, b = _rgb565(e0), _rgb565(e1)
        if fmt in (14, 15) or e0 > e1:
            palette = [a, b, tuple((2*x+y)//3 for x,y in zip(a,b)),
                       tuple((x+2*y)//3 for x,y in zip(a,b))]
        else:
            palette = [a, b, tuple((x+y)//2 for x,y in zip(a,b)), (0,0,0)]
        if fmt == 14:
            abits = int.from_bytes(block[:8], "little")
        elif fmt == 15:
            lo, hi = block[:2]
            if lo > hi:
                at = [lo,hi] + [((7-k)*lo+k*hi)//7 for k in range(1,7)]
            else:
                at = [lo,hi] + [((5-k)*lo+k*hi)//5 for k in range(1,5)] + [0,255]
            abits = int.from_bytes(block[2:8], "little")
        j = ix//_BC[fmt]
        x, y = (j % (W//4))*4, (j//(W//4))*4
        for k in range(16):
            sel = (selectors >> (2*k)) & 3
            if fmt == 14:
                alpha = ((abits >> (4*k)) & 15)*17
            elif fmt == 15:
                alpha = at[(abits >> (3*k)) & 7]
            else:
                alpha = 0 if e0 <= e1 and sel == 3 else 255
            ofs = ((y+k//4)*W+x+k%4)*4
            out[ofs:ofs+4] = bytes((*palette[sel], alpha))
    return bytes(out)


def _ppm(pixels):
    # P6, with an unobtrusive checker under transparent pixels for Tk preview.
    result = bytearray(W*H*3)
    if pixels[3::4] == b"\xff" * (W*H):
        for c in range(3):
            result[c::3] = pixels[c::4]
    else:
        for i in range(W*H):
            a = pixels[i*4+3]
            bg = 120 if ((i%W//8) ^ (i//W//8)) & 1 else 185
            for c in range(3):
                result[i*3+c] = (pixels[i*4+c]*a + bg*(255-a)+127)//255
    return f"P6\n{W} {H}\n255\n".encode("ascii") + bytes(result)


def preview_source(source_path) -> bytes:
    p = fs._file(source_path)
    if p.suffix.lower() != ".png":
        raise ValueError("请选择 .png 图片。")
    return _ppm(_png(fs._read(p, _LIMIT)))


def _wanted(ext, folder, name):
    return (ext.lower() in (b"vtf", b"vmt") and folder.lower() == b"materials/vgui/maps"
            and re.fullmatch(rb"[a-z0-9][a-z0-9_-]{0,95}", name, re.I | re.ASCII))


@lru_cache(maxsize=12)
def _pack_index(path, signature):
    return fs._entries(path, _wanted)


def _locations(game):
    found = {}
    # Only standard content layers. Never follow paths/instructions found inside the game.
    for layer in ("update", "left4dead2_dlc3", "left4dead2_dlc2", "left4dead2_dlc1", "left4dead2"):
        d = game if layer == "left4dead2" else game.parent / layer
        loose = d / "materials" / "vgui" / "maps"
        try:
            for i, p in enumerate(fs._dir(loose).iterdir()):
                if i > 4096:
                    raise ValueError("章节资源数量超出限制。")
                if p.suffix.lower() in (".vtf", ".vmt") and _ID.fullmatch(p.stem.lower()):
                    try:
                        found.setdefault(p.name.lower(), fs._file(p))
                    except (OSError, ValueError):
                        pass
        except FileNotFoundError:
            pass
        index = d / "pak01_dir.vpk"
        try:
            st = fs._file(index).stat()
        except FileNotFoundError:
            continue
        hits = _pack_index(index, (st.st_size, st.st_mtime_ns, st.st_ctime_ns, st.st_ino))
        for key, item in hits.items():
            found.setdefault(key.rsplit("/", 1)[1], item)
    return found


def _data(resource, limit):
    if isinstance(resource, Path):
        return fs._read(resource, limit)
    return fs._part_data(resource, limit)


def _slots(game):
    entries = _locations(game)
    slots = {}
    for mat, source in entries.items():
        if not mat.endswith(".vmt"):
            continue
        try:
            raw = _data(source, 32768)
            _, _, _, pairs = fs._flat(raw, "unlitgeneric")
            keys = [v[0].lower().replace("\\", "/") for k, v in pairs if k[0].lower() == "$basetexture"]
            if len(keys) != 1:
                continue
            ref = re.fullmatch(r"vgui/maps/([a-z0-9][a-z0-9_-]{0,95})(?:\.vtf)?", keys[0])
            if ref and ref[1]+".vtf" in entries:
                slots.setdefault(ref[1], (entries[ref[1]+".vtf"], mat[:-4]))
        except (ValueError, OSError):
            continue
    return slots


def list_assets(game_dir) -> list[dict]:
    """Discover real map-thumbnail VMT references and inspect their VTFs. No game writes."""
    game = fs._game(game_dir)
    result = []
    for slot, (res, name) in _slots(game).items():
        try:
            _vtf_layout(_data(res, _LIMIT))
            source = res if isinstance(res, Path) else res.vpk
            result.append({"id":slot, "label":name, "width":W, "height":H,
                           "source":str(source), "texture":f"{_FOLDER}/{slot}.vtf"})
        except (ValueError, OSError):
            continue
    return sorted(result, key=lambda a: (a["label"], a["id"]))


def _original(game, slot):
    slot = _valid_id(slot)
    pair = _slots(game).get(slot)
    if not pair:
        raise ValueError("在此安装目录中找不到已验证的章节缩略图槽位。")
    data = _data(pair[0], _LIMIT)
    _vtf_layout(data)
    return data


def preview_asset(game_dir, asset_id) -> bytes:
    """Return the source game's thumbnail as bounded binary PPM, never an exported game asset."""
    return _ppm(_pixels(_original(fs._game(game_dir), asset_id)))


def _vtf(pixels):
    if len(pixels) != W*H*4:
        raise ValueError("RGBA 像素数量无效。")
    head = bytearray(80)
    opaque = pixels[3::4] == b"\xff" * (W*H)
    flags = 0x030c | (0 if opaque else 0x2000)  # clamp, no LOD/mips; optional 8-bit alpha
    struct.pack_into("<4sIIIHHIHH", head, 0, b"VTF\0", 7, 2, 80, W, H, flags, 1, 0)
    struct.pack_into("<3f", head, 32, *(sum(pixels[c::4])/(255*W*H) for c in range(3)))
    struct.pack_into("<fiBiBBH", head, 48, 1.0, 0, 1, 13, 16, 8, 1)
    # Legacy VTF's separate, small BC1 thumbnail. One representative color per block;
    # the full-resolution RGBA image is lossless, including its alpha channel.
    low = bytearray()
    for by in range(2):
        for bx in range(4):
            samples = [4*((by*64+dy*16+8)*W+bx*64+dx*16+8) for dy in range(4) for dx in range(4)]
            r, g, b = [sum(pixels[i+c] for i in samples)//16 for c in range(3)]
            color = (r>>3)<<11 | (g>>2)<<5 | (b>>3)
            low.extend(struct.pack("<HHI", color, color, 0))
    return bytes(head+low)+pixels


def _package(slot, vtf):
    """The only generated VPK shape: addoninfo + one VTF in the maps material directory."""
    slot = _valid_id(slot)
    info = ('"AddonInfo"\n{\n\t"addonSteamAppID" "550"\n\t"addonVersion" "1"\n'
            f'\t"addonTitle" "Akuma artwork: {slot}"\n'
            '\t"addonDescription" "One local chapter preview. Generated by Akuma."\n'
            '\t"addonContent_Skin" "1"\n}\n').encode("ascii")
    tree = bytearray()
    payload = bytearray()
    for ext, d, name, part in ((b"txt", b" ", b"addoninfo", info),
                               (b"vtf", _FOLDER.encode("ascii"), slot.encode("ascii"), vtf)):
        tree.extend(ext+b"\0"+d+b"\0"+name+b"\0")
        tree.extend(struct.pack("<IHHIIH", zlib.crc32(part), 0, 0x7fff, len(payload), len(part), 0xffff))
        payload.extend(part)
        tree.extend(b"\0\0")
    tree.extend(b"\0")
    return struct.pack("<III", 0x55aa1234, 1, len(tree)) + tree + payload


def _assert_owned(blob, slot):
    if blob is None:
        return
    # An exact canonical package is required: no extra entries, hidden data, or third-party add-on.
    size = 80+64+W*H*4
    if len(blob) <= size or blob != _package(slot, _vtf(blob[-W*H*4:])):
        raise ValueError("目标同名文件不是本工具生成的该槽位插件，不覆盖或删除。")


def _target(game, slot):
    return fs._checked(game / "addons" / ("akuma_art_" + _valid_id(slot) + ".vpk"), missing=True)


def _snapshot(game, slot, source_path):
    src = fs._file(source_path)
    if src.suffix.lower() != ".png":
        raise ValueError("请选择 .png 图片。")
    raw = fs._read(src, _LIMIT)
    pix = _png(raw)
    original = _original(game, slot)
    target = _target(game, slot)
    prev = fs._current(target, _LIMIT)
    _assert_owned(prev, slot)
    new = _package(slot, _vtf(pix))
    plan = {"asset_id":slot, "game_dir":str(game), "source":str(src), "target":str(target),
            "width":W, "height":H, "source_sha256":fs._digest(raw),
            "original_sha256":fs._digest(original),
            "previous_sha256":None if prev is None else fs._digest(prev),
            "result_sha256":fs._digest(new)}
    return plan, original, prev, new


def plan_replacement(game_dir, asset_id, source_path) -> dict:
    """No writes. This exact snapshot must be explicitly confirmed before applying."""
    return _snapshot(fs._game(game_dir), _valid_id(asset_id), source_path)[0]


@contextlib.contextmanager
def _writing(target):
    # A simultaneous app instance must not interleave a restore and a replacement.
    lock = fs._checked(target.with_suffix(".akuma-lock"), missing=True)
    try:
        f = lock.open("xb")
    except FileExistsError as e:
        raise ValueError("此槽位正在操作中，或之前未正常退出。请检查锁文件：" + str(lock)) from e
    try:
        identity = os.fstat(f.fileno())
        yield
    finally:
        f.close()
        if os.path.samestat(identity, lock.lstat()):
            lock.unlink()


def apply_replacement(plan, backup_dir) -> str:
    """Create a rollback record first, then atomically publish only our dedicated add-on."""
    if not isinstance(plan, dict) or not all(isinstance(plan.get(k), str)
                                             for k in ("asset_id", "game_dir", "source")):
        raise ValueError("替换预览无效，请重新选择图片。")
    game = fs._game(plan["game_dir"])
    slot = _valid_id(plan["asset_id"])
    fresh, original, old, new = _snapshot(game, slot, plan["source"])
    if plan != fresh:
        raise ValueError("预览后资源、原图或目标已变化；请重新预览。")
    if old == new:
        raise ValueError("该槽位已使用这张图片。")
    target = _target(game, slot)
    fs._mkdir(target.parent)
    with _writing(target):
        if fs._current(target, _LIMIT) != old:
            raise ValueError("目标已变化，请重新预览。")
        directory = fs._make_backup(backup_dir, game, "art")
        fs._save_new(directory / "original.vtf", original)
        if old is not None:
            fs._save_new(directory / "before.vpk", old)
        ref = fs._record(directory, {"type":"akuma-art-1", "game":str(game), "slot":slot,
                                     "stock":fresh["original_sha256"], "before":fresh["previous_sha256"],
                                     "after":fresh["result_sha256"]})
        fs._atomic(target, new, old, _LIMIT)
    return ref


def restore_backup(backup_ref, game_dir) -> None:
    """Remove or restore only our exact current add-on, retaining game and other mods."""
    game = fs._game(game_dir)
    b, meta = fs._load_record(backup_ref, "art", game)
    slot = _valid_id(meta.get("slot"))
    target = _target(game, slot)
    stock = fs._read(b / "original.vtf", _LIMIT)
    _vtf_layout(stock)
    if fs._digest(stock) != meta.get("stock"):
        raise ValueError("备份的原图不完整。")
    old = fs._current(b / "before.vpk", _LIMIT)
    if "before" not in meta or (None if old is None else fs._digest(old)) != meta["before"]:
        raise ValueError("上一个版本的备份不完整。")
    _assert_owned(old, slot)
    with _writing(target):
        now = fs._current(target, _LIMIT)
        if now is None or fs._digest(now) != meta.get("after"):
            raise ValueError("当前插件与备份记录不一致；没有改动。请按逆序恢复。")
        _assert_owned(now, slot)
        if old is not None:
            fs._atomic(target, old, now, _LIMIT)
        else:
            if fs._file(target).stat().st_nlink != 1 or fs._current(target, _LIMIT) != now:
                raise ValueError("目标文件已改变或是硬链接；没有删除。")
            target.unlink()

