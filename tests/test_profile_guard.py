"""Synthetic file policy tests, never reading a real account's configuration."""
import json
import os
import stat
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from akuma_max import state


class ProfileGuards(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / "profile"

    def test_network_drives_are_rejected_before_any_filesystem_call(self):
        with patch.object(state, "_local_drive", return_value=False), \
                patch.object(Path, "lstat", side_effect=AssertionError("stat before drive gate")), \
                patch.object(Path, "open", side_effect=AssertionError("read before drive gate")), \
                patch.object(Path, "mkdir", side_effect=AssertionError("mkdir before drive gate")):
            prefs, warning = state.load_preferences(self.root)
            self.assertTrue(warning)
            self.assertEqual(state.read_notice_revision(self.root), "")
            with self.assertRaises(OSError):
                state.save_preferences(self.root, prefs)
            with self.assertRaises(OSError):
                state.write_notice_revision(self.root, "0.2.0")

    @unittest.skipUnless(os.name == "nt", "Windows UNC syntax")
    def test_unc_is_rejected_before_even_volume_detection(self):
        with patch.object(state, "_local_drive", side_effect=AssertionError("volume probe")), \
                patch.object(Path, "lstat", side_effect=AssertionError("network stat")):
            for name in ("settings.json", "notice-version.txt"):
                with self.assertRaises(OSError):
                    state._profile_path(Path(r"\\example.invalid\share\profile"), name)

    def test_parent_junction_stops_walk_before_leaf(self):
        parent = self.root.parent
        seen = []
        def simulated_lstat(item):
            seen.append(item)
            if item == self.root or self.root in item.parents:
                raise AssertionError("walk continued after link")
            return SimpleNamespace(st_mode=stat.S_IFDIR,
                st_file_attributes=getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 1024) if item == parent else 0)
        with patch.object(Path, "lstat", new=simulated_lstat):
            for filename in ("settings.json", "notice-version.txt"):
                with self.assertRaises(OSError):
                    state._profile_path(self.root, filename)
                self.assertEqual(seen[-1], parent)

    def test_invalid_or_oversized_settings_never_overwritten(self):
        self.root.mkdir()
        target = self.root / "settings.json"
        for raw in (b"not JSON", b"x" * (48 * 1024 + 1), b"[]"):
            target.write_bytes(raw)
            prefs, warning = state.load_preferences(self.root)
            self.assertTrue(warning)
            state.write_notice_revision(self.root, "0.2.0")
            with self.assertRaises(OSError):
                state.save_preferences(self.root, prefs)
            self.assertEqual(raw, target.read_bytes())
        self.assertEqual(state.read_notice_revision(self.root), "0.2.0")

    def test_unknown_keys_survive_a_preference_save(self):
        self.root.mkdir()
        target = self.root / "settings.json"
        target.write_text(json.dumps({"future_feature": {"enabled": True}}), encoding="utf-8")
        prefs, warning = state.load_preferences(self.root)
        self.assertFalse(warning)
        prefs.min_players = "3"
        state.save_preferences(self.root, prefs)
        self.assertEqual(json.loads(target.read_text(encoding="utf-8"))["future_feature"], {"enabled": True})
        self.assertEqual(state.load_preferences(self.root)[0].min_players, "3")
