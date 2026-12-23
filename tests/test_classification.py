"""Resource classification: synthetic archive indexes/loose directories only."""
import os
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import patch

from akuma_max import classification as c, mods


def member(folder, name, ext, *, pre=b"x", arc=0x7fff, offset=0, length=0):
    return folder, name, ext, pre, arc, offset, length


def index(rows, *, version=1, extra_index=b"", body=b""):
    groups = {}
    for folder, name, ext, pre, arc, off, length in rows:
        groups.setdefault(ext, {}).setdefault(folder, []).append((name, pre, arc, off, length))
    tree = bytearray()
    for ext, folders in groups.items():
        tree += ext + b"\0"
        for folder, files in folders.items():
            tree += folder + b"\0"
            for name, pre, arc, off, length in files:
                tree += name + b"\0" + struct.pack("<IHHIIH", 0, len(pre), arc, off, length, 65535) + pre
            tree += b"\0"
        tree += b"\0"
    tree += b"\0" + extra_index
    v2 = struct.pack("<4I", len(body), 0, 0, 0) if version == 2 else b""
    return struct.pack("<III", 0x55aa1234, version, len(tree)) + v2 + tree + body


class Labels(unittest.TestCase):
    def test_distinct_asset_paths_and_extensions(self):
        cases = {
            "maps/warehouse.bsp": "地图 · 关卡",
            "maps/warehouse.nav": "地图 · 导航网格",
            "missions/warehouse.txt": "地图 · 战役清单",
            "Models/Survivors/Survivor_Gambler.mdl": "角色 · 尼克",
            "models/survivors/survivor_teenangst_light.dx90.vtx": "角色 · 佐伊",
            "materials/models/survivors/mechanic/head.vtf": "角色 · 艾利斯",
            "models/weapons/arms/v_arm.mdl": "角色 · 第一人称手臂",
            "models/infected/hulk_dlc3.mdl": "感染者 · Tank",
            "models/infected/witch_bride.mdl": "感染者 · Witch",
            "models/infected/common_male_rural01.mdl": "感染者 · 普通感染者",
            "models/v_models/v_huntingrifle.mdl": "武器 · 狙击枪模型",
            "models/w_models/weapons/w_rifle_m16a2.mdl": "武器 · 步枪模型",
            "models/weapons/melee/v_katana.mdl": "武器 · 近战模型",
            "models/v_models/v_medkit.mdl": "物品 · 急救包",
            "scripts/weapon_rifle.txt": "脚本 · 武器参数",
            "scripts/vscripts/logic.nut": "脚本 · VScript",
            "modes/mode.txt": "脚本 · 模式定义",
            "scripts/hudlayout.res": "界面 · HUD 布局",
            "resource/ui/hud/teammatepanel.res": "界面 · HUD 布局",
            "materials/vgui/hud/team.vmt": "界面 · HUD 图像",
            "resource/left4dead2_schinese.txt": "界面 · 本地化文本",
            "sound/music/tank/theme.wav": "声音 · 音乐",
            "sound/weapons/machete/swing.wav": "声音 · 武器音效",
            "sound/player/items/pain_pills/use.wav": "声音 · 物品音效",
            "sound/player/footsteps/survivor/run.wav": "声音 · 脚步声",
            "sound/player/hunter/voice/alert.wav": "声音 · 特感语音",
            "maps/test_level_sounds.txt": "声音 · 关卡声音定义",
            "scripts/melee/katana.txt": "脚本 · 近战参数",
            "sound/player/survivor/voice/manager/intro.wav": "声音 · 幸存者语音",
            "sound/buttons/click.wav": "声音 · 界面音效",
            "particles/indoor.pcf": "特效 · 粒子",
            "media/intro.bik": "媒体 · 游戏视频",
        }
        for path, label in cases.items():
            with self.subTest(path=path):
                self.assertEqual(c.category(path), label)

    def test_not_filename_or_substring_inference(self):
        for path in ("Nick.vpk", "addoninfo.txt", "music/intro.wav", "docs/maps/test.bsp",
                     "maps/readme.txt", "sound/music/tank/readme.txt", "other/witch.mdl",
                     "scripts/vscripts/fake.nut.exe", "resource/left4dead2_report.txt"):
            self.assertIsNone(c.category(path), path)
        self.assertEqual(c.category("models/props/witch.mdl"), "模型 · 其他模型")
        self.assertEqual(c.category("models/survivors/survivor_gamblerish.mdl"), "角色 · 幸存者资源")
        self.assertEqual(c.category("models/infected/my_hunter_prop.mdl"), "感染者 · 其他模型")

    def test_member_and_display_boundaries(self):
        for path in ("/maps/a.bsp", "../maps/a.bsp", "models/../maps/a.bsp", r"C:\maps\a.bsp",
                     "models//a.mdl", "maps/a.bsp:hidden", "maps/CON.txt", "maps/a\u202e.bsp",
                     r"sound\music\a.wav", "maps/file . ", "maps/" + "a"*256 + ".bsp"):
            with self.subTest(path=path):
                self.assertFalse(c.safe_relative(path))
                self.assertIsNone(c.category(path))
        self.assertIsNone(c.vpk_name(b"bsp", b" ", b"maps/a"))
        self.assertIsNone(c.vpk_name(b"foo/bsp", b"maps", b"a"))
        self.assertIsNone(c.vpk_name(b"bsp", b"../maps", b"a"))
        self.assertIsNone(c.vpk_name(b"bsp", b"maps", b".."))
        self.assertEqual(c.vpk_name(b"bsp", b"maps", "测试".encode()), "maps/测试.bsp")
        self.assertEqual(c.vpk_name(b"bsp", b"maps", "地图".encode("gb18030")), "maps/地图.bsp")

    def test_evidence_is_bounded_deterministic_and_not_exporting_host_paths(self):
        e = c.Evidence()
        self.assertEqual(e.fields(), {"categories": ["未识别"], "category_evidence": {}, "classification_note": ""})
        for name in ("z", "lengthy", "a", "a"):
            path = "maps/" + name + ".bsp"
            e.add(c.category(path), path)
        self.assertEqual(e.fields()["category_evidence"], {"地图 · 关卡": "maps/a.bsp"})


class LocalScan(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.game = self.base / "Synthetic" / "left4dead2"
        self.add = self.game / "addons"
        self.work = self.add / "workshop"
        self.work.mkdir(parents=True)
        (self.game / "gameinfo.txt").write_text("GameInfo {}", encoding="ascii")

    def rows(self):
        return {r["key"]: r for r in mods.list_mods(self.game)}

    def test_multi_category_single_scan_without_payload_access(self):
        p = self.work / "526000.vpk"
        raw = index([member(b"maps", b"test", b"bsp", pre=b"", length=3),
                     member(b"sound/music/tank", b"theme", b"wav"),
                     member(b"models/survivors", b"survivor_gambler", b"mdl"),
                     member(b"maps", b"test2", b"bsp", pre=b"", length=2)],
                    version=2, body=b"abc")
        p.write_bytes(raw)
        before = p.stat().st_mtime_ns
        with patch.object(mods, "_entries", wraps=mods._entries) as reader, \
             patch.object(mods, "_part_data", side_effect=AssertionError("no payload reads")):
            row = self.rows()["workshop/526000.vpk"]
        self.assertEqual(reader.call_count, 1)
        self.assertEqual(row["source"], "workshop")  # local copy, not an online Workshop tag
        self.assertEqual(row["categories"], ["地图 · 关卡", "角色 · 尼克", "声音 · 音乐"])
        self.assertEqual(set(row["categories"]), set(row["category_evidence"]))
        self.assertEqual(row["classification_note"], "")
        self.assertEqual(p.stat().st_mtime_ns, before)
        self.assertEqual(p.read_bytes(), raw)
        self.assertFalse((self.game / "addonlist.txt").exists())

    def test_names_and_payload_text_are_not_evidence(self):
        (self.add / "Nick-Tank-AK47-Music.vpk").write_bytes(index([
            member(b" ", b"notes", b"txt", pre=b"models/survivors/survivor_namvet.mdl")]))
        (self.add / "Bill-HUD.vpk").write_bytes(b"PK\x03\x04 not a VPK")
        for row in self.rows().values():
            self.assertEqual(row["categories"], ["未识别"])
            self.assertEqual(row["category_evidence"], {})
            self.assertFalse(row["actionable"])

    def test_bad_or_late_corrupt_indexes_never_publish_speculative_tags(self):
        (self.add / "bad.vpk").write_bytes(index([member(b"maps", b"valid", b"bsp")],
                                                     extra_index=b"unconsumed"))
        row = self.rows()["bad.vpk"]
        self.assertEqual(row["categories"], ["未识别"])
        self.assertIn("索引", row["classification_note"])

    def test_out_of_range_unsafe_empty_and_adjacent_volume_rules(self):
        p = self.add / "sample_dir.vpk"
        p.write_bytes(index([member(b"models/survivors", b"survivor_gambler", b"mdl", pre=b"", length=3, arc=1),
                             member(b"maps", b"badspan", b"bsp", pre=b"", length=999),
                             member(b"maps", b"empty", b"nav", pre=b""),
                             member(b"../maps", b"badname", b"bsp"),
                             member(b" ", b"maps/fake", b"nav"),
                             member(b"sound/music", b"missing", b"wav", pre=b"", length=1, arc=42)]))
        (self.add / "sample_001.vpk").write_bytes(b"abc")
        with patch.object(mods, "_part_data", side_effect=AssertionError("no volume reads")):
            rows = self.rows()
        self.assertEqual(set(rows), {"sample_dir.vpk"})
        self.assertEqual(rows["sample_dir.vpk"]["categories"], ["角色 · 尼克"])
        self.assertIn("资源路径", rows["sample_dir.vpk"]["classification_note"])
        self.assertIn("分包", rows["sample_dir.vpk"]["classification_note"])
        (self.add / "sample_001.vpk").write_bytes(b"a")
        self.assertEqual(self.rows()["sample_dir.vpk"]["categories"], ["未识别"])

    def test_inline_only_archive_does_not_fetch_external_volume(self):
        (self.add / "single.vpk").write_bytes(index([member(b"sound/music", b"track", b"wav", arc=10)]))
        self.assertEqual(self.rows()["single.vpk"]["categories"], ["声音 · 音乐"])

    def test_missing_title_does_not_erase_valid_paths(self):
        (self.add / "bundle.vpk").write_bytes(index([member(b" ", b"addoninfo", b"txt", pre=b"broken"),
                                                     member(b"maps", b"chapter", b"bsp")]))
        row = self.rows()["bundle.vpk"]
        self.assertEqual(row["name"], "bundle")
        self.assertEqual(row["categories"], ["地图 · 关卡"])

    def test_unpacked_and_vpk_share_classification(self):
        folder = self.add / "loose"
        assets = folder / "sound" / "player" / "survivor" / "voice" / "mechanic"
        assets.mkdir(parents=True)
        (folder / "addoninfo.txt").write_text('AddonInfo { addonTitle Quiet }', encoding="ascii")
        (assets / "line.wav").write_bytes(b"x")
        (folder / "scripts").mkdir()
        (folder / "scripts" / "hudlayout.res").write_text("not executed", encoding="ascii")
        (self.work / "12.vpk").write_bytes(index([
            member(b"sound/player/survivor/voice/mechanic", b"line", b"wav"),
            member(b"scripts", b"hudlayout", b"res")]))
        rows = self.rows()
        self.assertEqual(rows["loose"]["category_evidence"], rows["workshop/12.vpk"]["category_evidence"])
        self.assertFalse(rows["loose"]["actionable"])
        self.assertEqual(rows["loose"]["name"], "Quiet")

    def test_invalid_loose_manifest_preserves_read_only_folder_evidence(self):
        folder = self.add / "loose"
        (folder / "maps").mkdir(parents=True)
        (folder / "addoninfo.txt").write_bytes(b"not a parseable manifest")
        (folder / "maps" / "demo.bsp").write_bytes(b"x")
        row = self.rows()["loose"]
        self.assertEqual(row["name"], "loose")
        self.assertEqual(row["categories"], ["地图 · 关卡"])
        self.assertFalse(row["actionable"])

    def test_loose_symlink_or_junction_is_not_followed(self):
        folder = self.add / "loose"
        folder.mkdir()
        (folder / "addoninfo.txt").write_text('AddonInfo { addonTitle X }', encoding="ascii")
        other = self.base / "outside"
        other.mkdir()
        (other / "private.bsp").write_bytes(b"x")
        try:
            os.symlink(other, folder / "maps", target_is_directory=True)
        except OSError:
            if os.name != "nt":
                self.skipTest("Directory links unavailable")
            import _winapi
            if not hasattr(_winapi, "CreateJunction"):
                self.skipTest("Junctions unavailable")
            _winapi.CreateJunction(str(other), str(folder / "maps"))
        row = self.rows()["loose"]
        self.assertEqual(row["categories"], ["未识别"])
        self.assertIn("跳过", row["classification_note"])
        self.assertNotIn("private", str(row))

    def test_scan_budgets_report_incomplete_not_a_negative_guess(self):
        p = self.add / "many.vpk"
        p.write_bytes(index([member(b"maps", b"chapter", b"bsp"),
                             member(b"sound/music", b"intro", b"wav")]))
        with patch.object(mods, "_PATHS_PER_VPK", 1):
            row = self.rows()["many.vpk"]
        self.assertEqual(row["categories"], ["地图 · 关卡"])
        self.assertIn("上限", row["classification_note"])
        with patch.object(mods, "_INDEX_REFRESH_LIMIT", 1):
            row = self.rows()["many.vpk"]
        self.assertEqual(row["categories"], ["未识别"])
        self.assertIn("总量", row["classification_note"])
        self.assertFalse((self.game / "addonlist.txt").exists())

    @unittest.skipUnless(os.name == "nt", "Windows drive-letter semantics")
    def test_mapped_or_unknown_volume_rejected_before_any_path_probe(self):
        for drive_type in (0, 1, 4, 5):
            with self.subTest(drive_type=drive_type):
                with patch.object(mods, "_drive_type", return_value=drive_type),                      patch.object(Path, "lstat", side_effect=AssertionError("remote path probed")):
                    with self.assertRaisesRegex(ValueError, "本机磁盘"):
                        mods.list_mods(self.game)
                    with self.assertRaisesRegex(ValueError, "本机磁盘"):
                        mods._checked(self.base / "backup", missing=True)

    @unittest.skipUnless(os.name == "nt", "Windows drive-letter semantics")
    def test_volume_cache_is_scoped_to_a_single_local_refresh(self):
        (self.add / "a.vpk").write_bytes(index([member(b"maps", b"a", b"bsp")]))
        (self.add / "b.vpk").write_bytes(index([member(b"maps", b"b", b"bsp")]))
        with patch.object(mods, "_drive_type", side_effect=[3, 4]) as query:
            self.assertEqual(len(self.rows()), 2)
            self.assertEqual(query.call_count, 1)
            with self.assertRaisesRegex(ValueError, "本机磁盘"):
                self.rows()
            self.assertEqual(query.call_count, 2)

    def test_no_following_stat_of_loose_manifest_or_companion_before_validation(self):
        outside = self.base / "outside"
        outside.mkdir()
        loose = self.add / "loose"
        loose.mkdir()
        targets = (loose / "addoninfo.txt", self.add / "bundle_dir.vpk")
        for link in targets:
            try:
                os.symlink(outside, link, target_is_directory=True)
            except OSError:
                if os.name != "nt":
                    self.skipTest("Directory links unavailable")
                import _winapi
                if not hasattr(_winapi, "CreateJunction"):
                    self.skipTest("Junctions unavailable")
                _winapi.CreateJunction(str(outside), str(link))
        (self.add / "bundle_000.vpk").write_bytes(index([member(b"maps", b"chunk", b"bsp")]))
        (self.add / "plain.vpk").write_bytes(index([member(b"maps", b"okay", b"bsp")]))
        original_stat = Path.stat
        def guard(path, *args, **kw):
            if path in targets and kw.get("follow_symlinks", True):
                raise AssertionError("probe would follow a not-yet-validated link")
            return original_stat(path, *args, **kw)
        with patch.object(Path, "stat", guard):
            rows = self.rows()
        self.assertEqual(set(rows), {"plain.vpk"})
        self.assertEqual(rows["plain.vpk"]["categories"], ["地图 · 关卡"])

    def test_loose_budget_is_honest_about_partial_evidence(self):
        folder = self.add / "loose"
        (folder / "maps").mkdir(parents=True)
        (folder / "addoninfo.txt").write_text('AddonInfo { addonTitle X }', encoding="ascii")
        (folder / "maps" / "a.bsp").write_bytes(b"x")
        with patch.object(mods, "_PATHS_PER_FOLDER", 1):
            row = self.rows()["loose"]
        self.assertEqual(row["categories"], ["未识别"])
        self.assertIn("上限", row["classification_note"])


if __name__ == "__main__":
    unittest.main()
