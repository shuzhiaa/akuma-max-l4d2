"""Original offline integration fixtures; neither Steam nor a real game is opened."""
from __future__ import annotations

import json
import os
import struct
import gc
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from akuma_max.jobs import WorkQueue
from akuma_max.state import Preferences, load_preferences, save_preferences, wallpaper_info


class PortableStateTests(unittest.TestCase):
    def test_read_missing_is_side_effect_free(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d) / "new"
            self.assertEqual(load_preferences(root), (Preferences(), ""))
            self.assertFalse(root.exists())

    def test_settings_roundtrip_and_atomic_temp_cleanup(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            p = Preferences(keywords="示例,Demo", favorites=["127.0.0.1:27015"])
            save_preferences(root, p)
            self.assertEqual(load_preferences(root), (p, ""))
            self.assertEqual([f.name for f in root.iterdir()], ["settings.json"])
            (root/"settings.json").write_bytes(b"{broken")
            self.assertTrue(load_preferences(root)[1])
            self.assertEqual((root/"settings.json").read_bytes(), b"{broken")

    def test_wrong_shape_and_huge_settings_do_not_load(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d); path = root/"settings.json"
            for value in (b"[]", b"a"*60000):
                path.write_bytes(value)
                self.assertTrue(load_preferences(root)[1])

    def test_wallpaper_header_dimensions(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d)/"test.png"
            for data in (b"hello", b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR"+struct.pack(">II",6000,6000)):
                path.write_bytes(data)
                with self.assertRaises(ValueError):
                    wallpaper_info(str(path))


class QueueTests(unittest.TestCase):
    def test_pending_cancel_and_active_write_blocks_exit(self):
        q = WorkQueue()
        release, started = threading.Event(), threading.Event()
        called = []
        def active():
            started.set()
            release.wait(3)
            return "safe"
        try:
            i = q.submit("active", "write", active, True)
            self.assertTrue(started.wait(2))
            with self.assertRaises(ValueError):
                q.submit("duplicate", "write", lambda: None)
            second = q.submit("pending", "queued", lambda: called.append(1))
            self.assertTrue(q.cancel(second))
            self.assertFalse(q.cancel(i))
            self.assertFalse(q.close())
            release.set()
            results = {e[0]: e[1:] for e in [q.events.get(timeout=3), q.events.get(timeout=3)]}
            self.assertEqual(results[i], ("已完成","safe"))
            self.assertEqual(results[second][0], "已取消")
            self.assertFalse(called)
        finally:
            release.set()
            q.close()

    def test_failure_does_not_poison_next_job(self):
        q = WorkQueue()
        try:
            def bad():
                raise ValueError("fixture failure")
            a = q.submit("first", "a", bad)
            b = q.submit("second", "b", lambda: 42)
            self.assertEqual(q.events.get(timeout=2), (a, "失败", "fixture failure"))
            self.assertEqual(q.events.get(timeout=2), (b, "已完成", 42))
        finally:
            q.close()


class DesktopInteractionTests(unittest.TestCase):
    def release_views(self):
        app = getattr(self, "app", None)
        if app is not None:
            app.work._thread.join(timeout=.3)
        self.app = self.root = None
        del app
        gc.collect()

    def setUp(self):
        # Tcl interpreters must be collected by the owning test thread, not a
        # later test's worker at an arbitrary cyclic-GC threshold.
        self.addCleanup(self.release_views)
        import tkinter as tk
        from akuma_max.ui import Workspace
        try:
            self.root = tk.Tk()
        except tk.TclError as exc:
            self.skipTest("A functioning Tcl/Tk display is required: "+str(exc))
        self.root.withdraw()
        self.parent = tempfile.TemporaryDirectory()
        self.addCleanup(self.parent.cleanup)
        self.folder = Path(self.parent.name)
        self.app = Workspace(self.root, self.folder/"profile")
        self.addCleanup(self.app.close)

    def wait_jobs(self):
        stop = time.monotonic()+3
        while self.app.callbacks and time.monotonic()<stop:
            self.root.update()
            time.sleep(.015)
        self.assertFalse(self.app.callbacks, "UI did not drain the work queue")

    def test_navigation_and_offline_start(self):
        from akuma_max.ui import PAGES
        for name, *_ in PAGES:
            self.app.nav[name].invoke()
            self.root.update_idletasks()
            self.assertEqual(self.app.current, name)
            self.assertEqual(self.app.views[name].frame.winfo_manager(), "pack")
        self.assertEqual(self.app.work.records(), [])
        self.assertFalse(self.app.data.exists())

    def test_async_server_filtering_and_reset(self):
        page = self.app.views["servers"]
        addr = "127.0.0.1:27015"
        result = dict(address=addr, name="Fixture Room", map="fixture_map", players=2, capacity=4, bots=0, ping_ms=16, tags="", connect_address=addr)
        with patch("akuma_max.servers.query_server", return_value=result) as fetch:
            page.address.set(addr)
            page.query(page.address.get())
            self.wait_jobs()
            fetch.assert_called_once()
            self.assertEqual(fetch.call_args.args, (addr,))
            self.assertIsInstance(fetch.call_args.kwargs["cancel_event"], threading.Event)
        self.assertEqual(len(page.table.lookup), 1)
        self.assertEqual(page.table.lookup["0"]["people"], "2 / 4")
        page.minp.set("3"); page.apply_filter()
        self.assertEqual(len(page.table.lookup), 0)
        page.minp.set(""); page.words.set("fIxTuRe"); page.apply_filter()
        self.assertEqual(len(page.table.lookup), 0)
        page.words.set(""); page.apply_filter()
        self.assertEqual(len(page.table.lookup), 1)
        self.assertEqual(self.app.work.records()[0].state,"已完成")

    def test_directory_lists_without_other_network_or_invented_ping(self):
        page = self.app.views["servers"]
        item = {"address":"192.0.2.1:27015", "name":"Directory Fixture", "map":"chapter_ex",
                "players":2,"capacity":4,"tags":"","source":"srcdslist","ping_ms":None}
        with patch("akuma_max.servers.community_servers", return_value=[item]) as directory, patch("akuma_max.servers.query_server") as udp:
            page.community(); self.wait_jobs()
            directory.assert_called_once()
            self.assertEqual(directory.call_args.args, ("campaign",))
            self.assertIsInstance(directory.call_args.kwargs["cancel_event"], threading.Event)
            udp.assert_not_called()
        self.assertEqual(page.table.lookup["0"]["ping"], "未测")
        self.assertEqual(page.table.lookup["0"]["origin"], "社区快照")
        page.maxp.set("1"); page.apply_filter()
        self.assertEqual(len(page.table.lookup),0)

    def test_unconfirmed_port_never_launches_game(self):
        p = self.app.views["servers"]
        p.table.fill([{"address":"127.0.0.1:27016","connect_address":"127.0.0.1:27016","connect_port_source":"assumed_query_port"}])
        p.table.tree.selection_set("0")
        with patch("akuma_max.online_ui.messagebox.askyesno", return_value=False) as confirm, patch.object(self.app,"open_link") as opener:
            p.connect()
            confirm.assert_called_once()
            self.assertIn("未确认", confirm.call_args.args[1])
            opener.assert_not_called()

    def test_steam_search_and_browser_handoff_are_distinct(self):
        p = self.app.views["workshop"]
        p.query.set("合成 物品 & 测试")
        with patch.object(self.app, "open_link") as opener, patch("akuma_max.workshop.search_items") as net:
            p.browse()
            self.assertTrue(opener.call_args.args[0].startswith("https://steamcommunity.com/"))
            self.assertIn("%", opener.call_args.args[0])
            net.assert_not_called()
        row = {"id":"123", "app_id":550, "title":"Synthetic", "url":"https://steamcommunity.com/sharedfiles/filedetails/?id=123"}
        with patch("akuma_max.workshop.get_item", return_value=row):
            p.id.set("123"); p.lookup(False); self.wait_jobs()
        p.table.tree.selection_set("0")
        with patch.object(self.app,"open_link") as opener:
            p.client()
            opener.assert_called_with("steam://url/CommunityFilePage/123")

    def test_mod_inventory_and_denied_write_no_side_effect(self):
        p = self.app.views["mods"]
        game = self.folder/"synthetic"/"left4dead2"
        addons = game/"addons"
        addons.mkdir(parents=True)
        (game/"gameinfo.txt").write_text('"GameInfo" {}', encoding="ascii")
        (addons/"sample.vpk").write_bytes(struct.pack("<3I", 0x55AA1234,1,1) + b"\0")
        addonlist = game/"addonlist.txt"
        addonlist.write_bytes(b'"AddonList"\r\n{\r\n"sample.vpk" "1"\r\n}\r\n')
        self.app.prefs.game_dir = str(game)
        original = {f.relative_to(game): f.read_bytes() for f in game.rglob("*") if f.is_file()}
        p.scan(); self.wait_jobs()
        self.assertEqual(len(p.table.lookup), 1)
        self.assertEqual(p.table.lookup["0"]["enabled"], True)
        p.table.tree.selection_set("0")
        with patch("akuma_max.local_ui.messagebox.askyesno", return_value=False) as confirm:
            p.toggle(False)
            confirm.assert_called_once()
        self.assertEqual({f.relative_to(game): f.read_bytes() for f in game.rglob("*") if f.is_file()}, original)
        self.assertFalse((self.app.data/"backups").exists())

    def test_real_chapter_ui_compare_commit_and_restore(self):
        import tkinter as tk
        from tkinter import ttk
        game = self.folder/"fixture-install"/"left4dead2"
        tiles = game/"materials"/"vgui"/"maps"
        tiles.mkdir(parents=True)
        (game/"gameinfo.txt").write_text("GameInfo {}",encoding="ascii")
        (tiles/"field_note.vmt").write_bytes(b'UnlitGeneric { "$basetexture" "vgui/maps/field_art" }')
        header = bytearray(80)
        header[:4] = bytes((86,84,70,0))
        struct.pack_into("<III",header,4,7,2,80)
        struct.pack_into("<HH",header,16,256,128)
        struct.pack_into("<H",header,24,1)
        struct.pack_into("<i",header,52,0)
        header[56] = 1
        struct.pack_into("<i",header,57,-1)
        struct.pack_into("<H",header,63,1)
        stock = bytes(header) + bytes([16,32,64,255])*256*128
        (tiles/"field_art.vtf").write_bytes(stock)
        source = self.folder/"own.png"
        im = tk.PhotoImage(master=self.root,width=256,height=128)
        im.put("#769367",to=(0,0,256,128)); im.write(str(source),format="png")
        self.app.prefs.game_dir = str(game)
        self.app.show("assets"); p = self.app.views["assets"]
        p.scan(); self.wait_jobs()
        self.assertEqual(len(p.table.lookup),1)
        p.table.tree.selection_set("0")
        popups = []
        real_top = tk.Toplevel
        def hidden_dialog(*args,**kw):
            win = real_top(*args,**kw);win.withdraw();popups.append(win);return win
        with patch("akuma_max.local_ui.filedialog.askopenfilename", return_value=str(source)), patch("akuma_max.local_ui.tk.Toplevel", side_effect=hidden_dialog):
            p.replace(); self.wait_jobs()
        self.assertEqual(len(popups),1)
        win = popups[0]
        self.assertEqual(len(win.image_refs),2)
        self.assertEqual([(i.width(),i.height()) for i in win.image_refs],[(256,128),(256,128)])
        self.assertFalse((game/"addons").exists(),"comparison must never write game files")
        def children(parent):
            for child in parent.winfo_children():
                yield child
                yield from children(child)
        commit = next(c for c in children(win) if isinstance(c,ttk.Button) and str(c.cget("text")).startswith("确认："))
        commit.invoke();self.wait_jobs()
        generated = list((game/"addons").glob("akuma_art_*.vpk"))
        self.assertEqual(len(generated),1)
        self.assertEqual((tiles/"field_art.vtf").read_bytes(), stock)
        refs = list((self.app.data/"backups"/"assets").rglob("manifest.json"))
        self.assertEqual(len(refs),1)
        from akuma_max import assets
        with patch("akuma_max.local_ui.filedialog.askopenfilename",return_value=str(refs[0])), patch("akuma_max.local_ui.messagebox.askyesno",return_value=True):
            p.restore("assets",assets.restore_backup); self.wait_jobs()
        self.assertFalse(generated[0].exists())
        self.assertEqual((tiles/"field_art.vtf").read_bytes(),stock)

    def test_wallpaper_preview_and_persisted_reset(self):
        import tkinter as tk
        path = self.folder/"color.png"
        image = tk.PhotoImage(master=self.root,width=3,height=2)
        image.put("#4c7b60",to=(0,0,3,2))
        image.write(str(path),format="png")
        p = self.app.views["appearance"]
        with patch("akuma_max.ui.filedialog.askopenfilename", return_value=str(path)):
            p.preview()
        self.assertEqual(self.app.preview_path, str(path))
        self.assertFalse(self.app.data.exists())
        p.apply()
        self.assertEqual(load_preferences(self.app.data)[0].wallpaper, str(path))
        p.reset()
        self.assertEqual(load_preferences(self.app.data)[0].wallpaper,"")
        self.assertIsNone(self.app.wall_image)
        self.assertTrue(path.is_file())

    def test_open_link_never_dispatches_arbitrary_uri(self):
        with patch("webbrowser.open") as browser:
            self.app.open_link("https://steamcommunity.com.evil.invalid/")
            self.app.open_link("file:///C:/")
            browser.assert_not_called()
        self.assertIn("未识别", self.app.status.get())


if __name__ == "__main__":
    unittest.main()
