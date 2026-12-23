"""Only temporary, synthetic installations are used."""
import json
import os
import stat
import struct
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch
import zlib
from pathlib import Path

from akuma_max import mods


def fixture_vpk(info, *, version=1, ext_index=0x7fff, pre=4):
    """One literal root entry with a mix of directory preload and payload bytes."""
    tree = b"txt\0 \0addoninfo\0"
    tree += struct.pack("<IHHIIH", zlib.crc32(info), pre, ext_index, 0, len(info)-pre, 65535)
    tree += info[:pre] + b"\0\0\0"
    body = info[pre:] if ext_index == 0x7fff else b""
    header = struct.pack("<III", 0x55aa1234, version, len(tree))
    if version == 2:
        header += struct.pack("<4I", len(body), 0, 0, 0)
    return header + tree + body


def dir_link(target, link, ctx):
    try:
        os.symlink(target, link, target_is_directory=True)
    except OSError:
        if os.name == "nt":
            import _winapi
            if hasattr(_winapi, "CreateJunction"):
                _winapi.CreateJunction(str(target), str(link))
                return
        ctx.skipTest("Directory links unavailable here")


class ModTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.root = self.base / "SyntheticInstall"
        self.game = self.root / "left4dead2"
        self.add = self.game / "addons"
        self.work = self.add / "workshop"
        self.work.mkdir(parents=True)
        (self.game / "gameinfo.txt").write_text("GameInfo {}", encoding="utf8")
        self.conf = self.game / "addonlist.txt"
        self.backups = self.base / "backups"
        self.simple = self.add / "sample.vpk"
        self.name = b'"AddonInfo" { "addonTitle" "Quiet Valley" "addonAuthor" "Fixture" }'
        self.simple.write_bytes(fixture_vpk(self.name))

    def test_addoninfo_switches_and_no_guess(self):
        (self.work / "64350.vpk").write_bytes(fixture_vpk(self.name.replace(b"Quiet Valley", b"Workshop valley"), version=2))
        (self.add / "unlisted.vpk").write_bytes(b"unknown")
        (self.add / "readme.txt").write_text("inert")
        self.conf.write_bytes(b'// comment\r\n"AddonList" { "SAMPLE.VPK" "0" "workshop\\64350.vpk" "1" "../other.vpk" "1" }')
        results = {item["key"]:item for item in mods.list_mods(str(self.root))}
        self.assertEqual(set(results), {"sample.vpk", "workshop/64350.vpk", "unlisted.vpk"})
        self.assertEqual(results["sample.vpk"]["name"], "Quiet Valley")
        self.assertEqual(results["sample.vpk"]["author"], "Fixture")
        self.assertIs(results["sample.vpk"]["enabled"], False)
        self.assertEqual(results["workshop/64350.vpk"]["source"], "workshop")
        self.assertIs(results["workshop/64350.vpk"]["enabled"], True)
        self.assertIsNone(results["unlisted.vpk"]["enabled"])
        self.assertFalse(self.backups.exists())

    def test_multipart_and_unpacked_directory(self):
        (self.add / "map_dir.vpk").write_bytes(fixture_vpk(self.name, ext_index=0))
        (self.add / "map_000.vpk").write_bytes(self.name[4:])
        (self.add / "project").mkdir()
        (self.add / "project" / "addoninfo.txt").write_bytes(self.name.replace(b"Quiet Valley", b"Unpacked"))
        names = {Path(x["path"]).name:x["name"] for x in mods.list_mods(self.game)}
        self.assertEqual(names, {"map_dir.vpk":"Quiet Valley", "project":"Unpacked", "sample.vpk":"Quiet Valley"})

    def test_unknown_cases_not_writable(self):
        for raw in [b'AddonList { sample.vpk 2 }', b'AddonList { sample.vpk 1 SAMPLE.VPK 0 }',
                    b'AddonList { sample.vpk 0', b'AddonList { }', b'#base "outside.cfg"\nAddonList { sample.vpk 0 }']:
            with self.subTest(raw=raw):
                self.conf.write_bytes(raw)
                self.assertIsNone(mods.list_mods(self.game)[0]["enabled"])
                with self.assertRaises(ValueError):
                    mods.set_mod_enabled(self.game, self.simple, True, self.backups)
                self.assertEqual(self.conf.read_bytes(), raw)
        self.assertFalse(self.backups.exists())

    def test_roundtrip_one_digit_retains_whitespace_comments_and_encoding(self):
        text = '// 自制 fixture\r\n"AddonList"\r\n{\r\n\t"sample.vpk"  "0"   // keep!\r\n\t"other.vpk" "1"\r\n}\r\n'
        for enc, bom in (("utf-8", b"\xef\xbb\xbf"), ("utf-16-le", b"\xff\xfe"),
                         ("utf-16-be", b"\xfe\xff"), ("gb18030", b"")):
            with self.subTest(enc=enc):
                self.conf.write_bytes(bom+text.encode(enc))
                ref = Path(mods.set_mod_enabled(str(self.root), str(self.simple), True, str(self.backups)))
                changed = bom + text.replace('"0"', '"1"', 1).encode(enc)
                self.assertEqual(self.conf.read_bytes(), changed)
                self.assertEqual((ref.parent / "before.txt").read_bytes(), bom+text.encode(enc))
                mods.restore_mod_backup(str(ref), str(self.game))
                self.assertEqual(self.conf.read_bytes(), bom+text.encode(enc))

    def test_restore_refuses_conflict_and_forged_record(self):
        raw = b'AddonList { sample.vpk 0 }'
        self.conf.write_bytes(raw)
        ref = Path(mods.set_mod_enabled(self.game, self.simple, True, self.backups))
        self.conf.write_bytes(b"// hand edit\n" + self.conf.read_bytes())
        changed = self.conf.read_bytes()
        with self.assertRaises(ValueError):
            mods.restore_mod_backup(ref, self.root)
        self.assertEqual(self.conf.read_bytes(), changed)
        metadata = json.loads(ref.read_text(encoding="utf8"))
        metadata["key"] = "../outside.vpk"
        ref.write_text(json.dumps(metadata), encoding="utf8")
        with self.assertRaises(ValueError):
            mods.restore_mod_backup(ref, self.game)
        self.assertEqual(self.conf.read_bytes(), changed)

    def test_path_scope_and_junctions(self):
        other = self.base / "elsewhere"
        other.mkdir()
        (other / "outside.vpk").write_bytes(fixture_vpk(self.name))
        self.conf.write_text('AddonList { sample.vpk 0 }', encoding="utf8")
        with self.assertRaises(ValueError):
            mods.set_mod_enabled(self.game, other / "outside.vpk", True, self.backups)
        with self.assertRaises(ValueError):
            mods.set_mod_enabled(self.game, self.add / ".." / "addons" / "sample.vpk", True, self.backups)
        with self.assertRaises(ValueError):
            mods.set_mod_enabled(self.game, self.simple, True, self.game / "inside")
        self.work.rmdir()
        dir_link(other, self.work, self)
        rows = mods.list_mods(self.game)
        self.assertEqual([r["key"] for r in rows], ["sample.vpk"])
        with self.assertRaises(ValueError):
            mods.set_mod_enabled(self.game, self.work / "outside.vpk", True, self.backups)

    def test_windows_reserved_name_api_prefers_new_checker(self):
        with patch.object(os.path, "isreserved", return_value=True, create=True) as checker:
            with patch.object(Path, "is_reserved", side_effect=AssertionError("deprecated call"), create=True):
                self.assertTrue(mods._reserved_segment("CON"))
            checker.assert_called_once_with("CON")
        if os.name == "nt":
            self.assertTrue(mods._reserved_segment("NUL"))
            with self.assertRaises(ValueError):
                mods._checked(self.game / "NUL" / "file.txt", missing=True)

    def test_explicit_actionability_for_loose_unknown_invalid_and_readonly_entries(self):
        loose = self.add / "author_project"
        loose.mkdir()
        (loose / "addoninfo.txt").write_bytes(self.name)
        (self.add / "unknown.vpk").write_bytes(fixture_vpk(self.name))
        broken = self.add / "wrong.vpk"
        broken.write_bytes(b"not really a package")
        self.conf.write_bytes(b'AddonList { author_project 1 sample.vpk 0 wrong.vpk 1 gone.vpk 0 }')
        rows = {r["key"]:r for r in mods.list_mods(self.game)}
        self.assertNotIn("gone.vpk",rows)
        self.assertEqual((rows["author_project"]["kind"],rows["author_project"]["enabled"],
                          rows["author_project"]["actionable"]),("folder",True,False))
        self.assertEqual((rows["sample.vpk"]["kind"],rows["sample.vpk"]["actionable"]),("vpk",True))
        self.assertFalse(rows["unknown.vpk"]["actionable"])
        self.assertFalse(rows["wrong.vpk"]["actionable"])
        for p in (loose, broken):
            with self.assertRaises(ValueError):
                mods.set_mod_enabled(self.game, p, False, self.backups)
        mode = self.conf.stat().st_mode
        self.conf.chmod(mode & ~(stat.S_IWUSR | stat.S_IWGRP | stat.S_IWOTH))
        try:
            frozen = {r["key"]:r for r in mods.list_mods(self.game)}
            self.assertIs(frozen["sample.vpk"]["enabled"],False)
            self.assertFalse(frozen["sample.vpk"]["actionable"])
            with self.assertRaises(ValueError):
                mods.set_mod_enabled(self.game,self.simple,True,self.backups)
        finally:
            self.conf.chmod(mode)
        self.assertFalse(self.backups.exists())

    def _pause_writer(self, action, operand):
        # A real second interpreter holds the product lock at the last possible
        # point before its edit. Never launched against any real game directory.
        ready = self.base / ("ready-"+str(time.monotonic_ns()))
        script = """
import os, sys
from pathlib import Path
from akuma_max import mods
kind, game, operand, backups, ready = sys.argv[1:]
commit = mods._atomic
def pause(*args):
    Path(ready).write_text('ready', encoding='ascii')
    if sys.stdin.buffer.read(1) == b'!':
        os._exit(23)
    return commit(*args)
mods._atomic = pause
if kind == 'toggle':
    mods.set_mod_enabled(game, operand, True, backups)
else:
    mods.restore_mod_backup(operand, game)
"""
        child = subprocess.Popen([sys.executable,"-B","-c",script,action,str(self.root),str(operand),
                                  str(self.backups),str(ready)],stdin=subprocess.PIPE,
                                 stdout=subprocess.PIPE,stderr=subprocess.PIPE,
                                 cwd=Path(__file__).resolve().parents[1],
                                 creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
        def cleanup():
            if child.poll() is None:
                child.kill()
            child.communicate(timeout=5)
        self.addCleanup(cleanup)
        deadline = time.monotonic()+10
        while not ready.exists() and child.poll() is None and time.monotonic() < deadline:
            time.sleep(.02)
        if not ready.exists():
            if child.poll() is None:
                child.kill()
            _,problem=child.communicate(timeout=5)
            self.fail("Writer did not reach the test gate: "+problem.decode(errors="replace"))
        return child

    def test_separate_process_conflicting_set_and_restore_have_no_lost_update(self):
        other = self.add / "other.vpk"
        other.write_bytes(fixture_vpk(self.name))
        self.conf.write_bytes(b'AddonList { sample.vpk 0 other.vpk 0 }')
        old_other = mods.set_mod_enabled(self.game,other,True,self.backups)
        child = self._pause_writer("toggle", self.simple)
        records = set(self.backups.iterdir())
        for operation in (lambda: mods.set_mod_enabled(self.game,other,False,self.backups),
                          lambda: mods.restore_mod_backup(old_other,self.game)):
            with self.assertRaisesRegex(ValueError, "Akuma"):
                operation()
        self.assertEqual(set(self.backups.iterdir()),records)
        self.assertEqual(self.conf.read_bytes(),b'AddonList { sample.vpk 0 other.vpk 1 }')
        _, err = child.communicate(input=b"+",timeout=5)
        self.assertEqual(child.returncode,0,err)
        self.assertEqual(self.conf.read_bytes(),b'AddonList { sample.vpk 1 other.vpk 1 }')
        undo = mods.set_mod_enabled(self.game,other,False,self.backups)
        restore = self._pause_writer("restore",undo)
        with self.assertRaisesRegex(ValueError,"Akuma"):
            mods.set_mod_enabled(self.root,self.simple,False,self.backups)
        _, err = restore.communicate(input=b"+",timeout=5)
        self.assertEqual(restore.returncode,0,err)
        self.assertEqual(self.conf.read_bytes(),b'AddonList { sample.vpk 1 other.vpk 1 }')

    def test_process_crash_releases_lock_without_deleting_stale_files(self):
        initial = b'AddonList { sample.vpk 0 }'
        self.conf.write_bytes(initial)
        child = self._pause_writer("toggle",self.simple)
        child.communicate(input=b"!",timeout=5)
        self.assertEqual(child.returncode,23)
        self.assertEqual(self.conf.read_bytes(),initial)
        ref = mods.set_mod_enabled(self.game,self.simple,True,self.backups)
        mods.restore_mod_backup(ref,self.root)
        self.assertEqual(self.conf.read_bytes(),initial)
        self.assertEqual({p.name for p in self.game.iterdir()},{"gameinfo.txt","addons","addonlist.txt"})

    def test_untrusted_index_declared_length_crc_and_read_only_paths(self):
        v = fixture_vpk(self.name)
        for data in [v[:-2], v[:-1]+b"N", struct.pack("<3I", 0x55aa1234, 1, 2**30)]:
            self.simple.write_bytes(data)
            self.assertEqual(mods.list_mods(self.game)[0]["name"], "sample")
        badroot = self.base / "not-game"
        badroot.mkdir()
        with self.assertRaises(ValueError):
            mods.list_mods(badroot)
        self.assertEqual(list(badroot.iterdir()), [])


if __name__ == "__main__":
    unittest.main()

