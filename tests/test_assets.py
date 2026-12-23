"""Synthetic fixtures: these tests need neither Steam nor any commercial game data."""
import json
import os
import struct
import tempfile
import unittest
import zlib
from pathlib import Path

from akuma_max import assets, mods


WIDTH, HEIGHT = 256, 128
MAT = b'UnlitGeneric\n{\n "$basetexture" "vgui/maps/test_chapter"\n "$translucent" "1"\n}\n'


def chunk(name, data):
    return struct.pack(">I", len(data)) + name + data + struct.pack(">I", zlib.crc32(name+data))


def png(color=b"\xc2\x33\x15\xff", w=WIDTH, h=HEIGHT, filtered=False):
    step = len(color)
    line = color*w
    rows = []
    for y in range(h):
        mode = y % 5 if filtered else 0
        lineout = bytearray(line)
        if mode:
            for x, real in enumerate(line):
                a = line[x-step] if x >= step else 0
                b = line[x] if y else 0
                c = line[x-step] if x >= step and y else 0
                pred = {1:a,2:b,3:(a+b)//2}.get(mode)
                if pred is None:
                    pred = min((a,b,c), key=lambda v: abs(a+b-c-v))
                lineout[x] = (real-pred) % 256
        rows.append(bytes([mode])+lineout)
    header = struct.pack(">IIBBBBB", w, h, 8, 6 if step == 4 else 2, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", zlib.compress(b"".join(rows))) + chunk(b"IEND", b"")


def vtf(pixel=b"\x01\x52\xd2\xff", *, fmt=0, size=(WIDTH, HEIGHT), version=2, mips=1):
    w,h = size
    head = bytearray(88 if version >= 3 else 80)
    head[:4] = b"VTF\0"
    struct.pack_into("<III", head, 4, 7, version, len(head))
    struct.pack_into("<HH", head, 16, w,h)
    struct.pack_into("<H", head, 24, 1)
    struct.pack_into("<i", head, 52, fmt)
    head[56] = mips
    struct.pack_into("<i", head, 57, -1)
    struct.pack_into("<H", head, 63, 1)
    if version >= 3:
        struct.pack_into("<I", head, 68, 1)
        struct.pack_into("<II", head, 80, 0x30, len(head))
    if fmt in (13,14,15,20):
        size = (w//4)*(h//4)
    else:
        size = w*h
    return bytes(head) + (b"\0"*(len(pixel)*size//4) if mips == 2 else b"") + pixel*size


def pack_split(vmat, vtexture):
    """v2 fixture: the VMT is in preload; the VTF's remaining data goes to chunk 002."""
    folder = b"materials/vgui/maps\0test_chapter\0"
    a = b"vmt\0"+folder+struct.pack("<IHHIIH",zlib.crc32(vmat),len(vmat),0x7fff,0,0,65535)+vmat+b"\0\0"
    b = b"vtf\0"+folder+struct.pack("<IHHIIH",zlib.crc32(vtexture),10,2,3,len(vtexture)-10,65535)+vtexture[:10]+b"\0\0"
    records = a+b+b"\0"
    header = struct.pack("<7I",0x55aa1234,2,len(records),0,0,0,0)
    return header+records, b"PAD"+vtexture[10:]


def independently_read_addon(path):
    data = path.read_bytes()
    magic, version, n = struct.unpack_from("<3I",data)
    if (magic,version) != (0x55aa1234,1):
        raise AssertionError("Unexpected archive format")
    table = memoryview(data)[12:12+n].tobytes()
    i = 0
    def string():
        nonlocal i
        end = table.index(b"\0",i)
        value = table[i:end]
        i = end+1
        return value
    result = {}
    while suffix := string():
        while folder := string():
            while stem := string():
                crc, pre, shard, ofs, length, stop = struct.unpack_from("<IHHIIH",table,i)
                i += 18
                if shard != 32767 or stop != 65535 or pre != 0:
                    raise AssertionError("Unexpected generated archive layout")
                entry = data[12+n+ofs:12+n+ofs+length]
                if zlib.crc32(entry) != crc:
                    raise AssertionError("Wrong generated checksum")
                key = stem+b"."+suffix if folder == b" " else folder+b"/"+stem+b"."+suffix
                result[key] = entry
    if i != n:
        raise AssertionError("Trailing directory data")
    return result


class ArtworkTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.root = self.base / "SyntheticInstall"
        self.game = self.root / "left4dead2"
        self.maps = self.game / "materials" / "vgui" / "maps"
        self.maps.mkdir(parents=True)
        (self.game / "gameinfo.txt").write_text("GameInfo {}",encoding="utf8")
        self.mat = self.maps / "sample_card.vmt"
        self.stock = self.maps / "test_chapter.vtf"
        self.mat.write_bytes(MAT)
        self.stock.write_bytes(vtf())
        self.png = self.base / "MyArtwork.png"
        self.png.write_bytes(png())
        self.backup = self.base / "Saved"

    def test_observed_referenced_slots_only_and_readonly_preview(self):
        (self.maps / "orphan.vtf").write_bytes(vtf())
        (self.maps / "bad.vmt").write_bytes(MAT.replace(b"vgui/maps/test_chapter",b"../../../orphan"))
        rows = assets.list_assets(self.root)
        self.assertEqual([(r["id"],r["label"],r["width"],r["height"]) for r in rows],
                         [("test_chapter","sample_card",256,128)])
        preview = assets.preview_asset(self.game,"test_chapter")
        self.assertEqual(preview,b"P6\n256 128\n255\n" + b"\x01\x52\xd2"*(WIDTH*HEIGHT))
        p = assets.plan_replacement(self.root,"test_chapter",self.png)
        self.assertFalse((self.game / "addons").exists())
        self.assertFalse(self.backup.exists())
        self.assertTrue(p["target"].endswith("akuma_art_test_chapter.vpk"))

    def test_split_game_archive_v2_and_bc_preview(self):
        self.mat.unlink()
        self.stock.unlink()
        # BC1 color index 0 everywhere, 0xf800 = pure red.
        texture = vtf(struct.pack("<HHI",0xf800,0,0),fmt=13,version=5)
        table,chunkdata = pack_split(MAT, texture)
        (self.game/"pak01_dir.vpk").write_bytes(table)
        c = self.game/"pak01_002.vpk"
        c.write_bytes(chunkdata)
        self.assertEqual([r["id"] for r in assets.list_assets(self.root)], ["test_chapter"])
        self.assertEqual(assets.preview_asset(self.game,"test_chapter")[-3:], b"\xff\0\0")
        c.write_bytes(chunkdata[:-2]+b"xx")
        self.assertEqual(assets.list_assets(self.root),[])
        with self.assertRaises(ValueError):
            assets.preview_asset(self.game,"test_chapter")
        self.assertFalse((self.game/"addons").exists())

    def test_bc2_bc3_mips_and_bgra(self):
        green = struct.pack("<HHI",0x07e0,0,0)
        for texture in (vtf(b"\xff"*8+green,fmt=14),
                        vtf(b"\xff\0"+b"\0"*6+green,fmt=15,version=4),
                        vtf(b"\0\xff\0\xff",fmt=12,mips=2)):
            self.stock.write_bytes(texture)
            self.assertEqual(assets.preview_asset(self.root,"test_chapter")[-3:],b"\0\xff\0")

    def test_png_filters_rgb_rgba_and_alpha(self):
        for color in (b"\x27\xc2\xb8",b"\x27\xc2\xb8\xff",b"\x27\xc2\xb8\x70"):
            self.png.write_bytes(png(color,filtered=True))
            exp = color if len(color) == 4 else color+b"\xff"
            self.assertEqual(assets._png(self.png.read_bytes()), exp*(WIDTH*HEIGHT))
            ppm = assets.preview_source(self.png)
            self.assertTrue(ppm.startswith(b"P6\n256 128\n255\n"))
            self.assertEqual(len(ppm),len(b"P6\n256 128\n255\n")+3*WIDTH*HEIGHT)

    def test_apply_separate_addon_only_and_restore_initial_absence(self):
        stock = self.stock.read_bytes()
        p = assets.plan_replacement(self.game,"test_chapter",self.png)
        ref = Path(assets.apply_replacement(p,self.backup))
        target = Path(p["target"])
        parts = independently_read_addon(target)
        self.assertEqual(set(parts),{b"addoninfo.txt",b"materials/vgui/maps/test_chapter.vtf"})
        self.assertIn(b"550",parts[b"addoninfo.txt"])
        game_tex = parts[b"materials/vgui/maps/test_chapter.vtf"]
        self.assertEqual(game_tex[:16],b"VTF\0"+struct.pack("<III",7,2,80))
        self.assertEqual(struct.unpack_from("<HH",game_tex,16),(256,128))
        self.assertEqual(game_tex[144:],b"\xc2\x33\x15\xff"*(WIDTH*HEIGHT))
        self.assertEqual((ref.parent/"original.vtf").read_bytes(), stock)
        self.assertEqual(self.stock.read_bytes(), stock)
        self.assertEqual(mods.list_mods(self.game)[0]["name"],"Akuma artwork: test_chapter")
        self.assertFalse((self.game/"addonlist.txt").exists())
        assets.restore_backup(ref,self.root)
        self.assertFalse(target.exists())
        self.assertEqual(self.stock.read_bytes(), stock)

    def test_two_changes_restore_in_reverse_no_third_party_overwrite(self):
        plan1 = assets.plan_replacement(self.root,"test_chapter",self.png)
        r1 = assets.apply_replacement(plan1,self.backup)
        target = Path(plan1["target"])
        old = target.read_bytes()
        self.png.write_bytes(png(b"\xba\x1f\x4b\xff"))
        r2 = assets.apply_replacement(assets.plan_replacement(self.root,"test_chapter",self.png),self.backup)
        new = target.read_bytes()
        self.assertNotEqual(old,new)
        with self.assertRaises(ValueError):
            assets.restore_backup(r1,self.root)
        self.assertEqual(target.read_bytes(),new)
        assets.restore_backup(r2,self.root)
        self.assertEqual(target.read_bytes(),old)
        target.write_bytes(b"someone else's mod")
        with self.assertRaises(ValueError):
            assets.restore_backup(r1,self.root)
        with self.assertRaises(ValueError):
            assets.plan_replacement(self.root,"test_chapter",self.png)
        self.assertEqual(target.read_bytes(),b"someone else's mod")

    def test_stale_plan_slot_scope_and_external_backup(self):
        p = assets.plan_replacement(self.root,"test_chapter",self.png)
        with self.assertRaises(ValueError):
            assets.apply_replacement(dict(p,target=str(self.base/"outside.vpk")), self.backup)
        wrong = self.base / "outside.vpk"
        self.assertFalse(wrong.exists())
        for bad in ("../outside","a/b",r"a\b","x:y","fake","test_chapter.vtf"):
            with self.assertRaises(ValueError):
                assets.plan_replacement(self.root,bad,self.png)
        self.png.write_bytes(png(b"\xee\x33\x12\xff"))
        with self.assertRaises(ValueError):
            assets.apply_replacement(p, self.backup)
        fresh = assets.plan_replacement(self.root,"test_chapter",self.png)
        with self.assertRaises(ValueError):
            assets.apply_replacement(fresh, self.game/"inside")
        self.assertFalse(Path(fresh["target"]).exists())
        self.assertFalse((self.game/"inside").exists())

    def test_reject_invalid_files_truncation_and_wrong_dimensions(self):
        for data in [b"not a png", png(w=64,h=32), png()[:-5], png()+b"extra",
                     png()[:25]+b"XX"+png()[27:]]:
            self.png.write_bytes(data)
            with self.assertRaises(ValueError):
                assets.plan_replacement(self.root,"test_chapter",self.png)
        header = struct.pack(">IIBBBBB", WIDTH,HEIGHT,8,6,0,0,0)
        over = b"\x89PNG\r\n\x1a\n"+chunk(b"IHDR",header)+chunk(b"IDAT",zlib.compress(b"\0"*(4*WIDTH*HEIGHT*4)))+chunk(b"IEND",b"")
        self.png.write_bytes(over)
        with self.assertRaises(ValueError):
            assets.preview_source(self.png)
        for bad in [b"bad",vtf(size=(64,32)),vtf()[:-8],vtf(fmt=100)]:
            self.stock.write_bytes(bad)
            self.assertEqual(assets.list_assets(self.game),[])
        self.assertFalse((self.game/"addons").exists())

    def test_corrupted_rollback_artifacts_block_delete(self):
        plan = assets.plan_replacement(self.root,"test_chapter",self.png)
        ref = Path(assets.apply_replacement(plan,self.backup))
        target = Path(plan["target"])
        original = target.read_bytes()
        stockbak = ref.parent / "original.vtf"
        stockbak.write_bytes(b"changed")
        with self.assertRaises(ValueError):
            assets.restore_backup(ref,self.root)
        stockbak.write_bytes(self.stock.read_bytes())
        contents = json.loads(ref.read_text(encoding="utf8"))
        contents["slot"] = "../unrelated"
        ref.write_text(json.dumps(contents),encoding="utf8")
        with self.assertRaises(ValueError):
            assets.restore_backup(ref,self.root)
        self.assertEqual(target.read_bytes(),original)

    def test_junction_destination_rejected(self):
        target = self.base / "other"
        target.mkdir()
        link = self.game / "addons"
        try:
            os.symlink(target,link,target_is_directory=True)
        except OSError:
            if os.name != "nt":
                self.skipTest("Directory links unavailable")
            import _winapi
            if not hasattr(_winapi,"CreateJunction"):
                self.skipTest("NT junctions unavailable")
            _winapi.CreateJunction(str(target),str(link))
        with self.assertRaises(ValueError):
            assets.plan_replacement(self.root,"test_chapter",self.png)
        self.assertEqual(list(target.iterdir()),[])


if __name__ == "__main__":
    unittest.main()

