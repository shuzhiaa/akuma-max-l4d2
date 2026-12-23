"""Effective Steam facet parameters through real, offline Tk controls."""
from __future__ import annotations

import gc
import tempfile
import threading
import time
import tkinter as tk
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs,urlsplit

from akuma_max import PORTABLE_URL, PUBLIC_VERSION, STEAM_FRIENDS_URL, __version__, workshop
from akuma_max.notice import NOTICE_REVISION
from akuma_max.ui import Workspace


class OfficialFacetsView(unittest.TestCase):
    def setUp(self):
        gc.collect()
        try: self.root=tk.Tk()
        except tk.TclError as exc: self.skipTest(str(exc))
        self.root.withdraw()
        self.root.overrideredirect(True)
        self.root.attributes("-alpha",0)
        self.tmp=tempfile.TemporaryDirectory()
        self.app=Workspace(self.root,Path(self.tmp.name)/"fresh")
        self.root.geometry("940x620+20000+20000");self.root.deiconify()
        self.app.show("workshop");self.root.update()
        self.page=self.app.views["workshop"];self.facets=self.page.facets

    def tearDown(self):
        self.app.close();self.app.work._thread.join(timeout=.3)
        self.page=self.facets=self.app=self.root=None
        self.tmp.cleanup();gc.collect()

    def group(self,key):
        f=self.facets; f.group.set(workshop.STEAM_GROUP_LABELS[key])
        f.group_box.event_generate("<<ComboboxSelected>>");self.root.update_idletasks()

    def choose(self,key):
        f=self.facets; f.leaf.set(next(s for s,v in f.options.items() if v==key))
        f.tag_box.event_generate("<<ComboboxSelected>>");self.root.update_idletasks()

    def test_group_is_navigation_real_weapon_leaves_not_chinese_guesses(self):
        with patch.object(self.app,"open_link") as opened:
            self.group("Weapons")
            self.assertEqual(set(self.facets.options.values()),set(workshop.STEAM_TAG_GROUPS["Weapons"]))
            self.assertEqual(len(self.facets.options),9)
            self.assertNotIn("Weapons",self.facets.options.values())
            self.assertNotIn("二代连喷",str(self.facets.tag_box["values"]))
            self.assertEqual(self.facets.request_options()["tags"],())
            self.choose("Shotgun")
            self.assertTrue(any("霰弹枪" in n and "Shotgun" in n for n in self.facets.options))
            self.assertFalse(self.app.work.records());opened.assert_not_called()
            self.page.browse()
            params=parse_qs(urlsplit(opened.call_args.args[0]).query)
            self.assertEqual(params["requiredtags[]"],["Shotgun"])

    def test_cross_group_multiple_toggles_or_menu_remove(self):
        self.group("Weapons");self.choose("Shotgun")
        self.group("Game Content");self.choose("Sounds")
        self.assertEqual(self.facets.chosen,["Shotgun","Sounds"])
        self.assertIn("须同时匹配",self.facets.summary.get())
        self.group("Weapons");self.choose("Shotgun")
        self.assertEqual(self.facets.chosen,["Sounds"])
        self.group("Game Content");self.choose("Weapons")
        self.assertEqual(self.facets.request_options()["tags"],("Sounds","Weapons"))
        self.facets.menu.invoke(0);self.assertEqual(self.facets.chosen,["Weapons"])
        self.facets.reset_button.invoke()
        self.assertEqual(self.facets.request_options()["tags"],())
        self.assertFalse(self.app.work.records())

    def test_collection_disables_both_selectors_and_clears_chosen(self):
        self.group("Infected");self.choose("Tank")
        self.page.collections.set(True);self.page.sync_collection()
        self.assertEqual(str(self.facets.group_box.cget("state")),"disabled")
        self.assertEqual(str(self.facets.tag_box.cget("state")),"disabled")
        self.assertEqual(self.facets.request_options()["tags"],())
        self.page.collections.set(False);self.page.sync_collection()
        self.assertEqual(str(self.facets.group_box.cget("state")),"readonly")
        self.assertEqual(self.facets.request_options()["tags"],())

    def test_native_search_uses_selected_exact_values_not_group_or_filename(self):
        self.group("Weapons");self.choose("Pistol")
        self.group("Items");self.choose("Pills")
        self.page.query.set("unchanged & keyword")
        with patch("akuma_max.workshop.search_items",return_value=[]) as backend:
            self.page.search();limit=time.monotonic()+2
            while self.app.callbacks and time.monotonic()<limit:
                self.root.update();time.sleep(.005)
            backend.assert_called_once_with("unchanged & keyword",False,tags=("Pistol","Pills"),sort="default")
        self.assertFalse(self.app.callbacks);self.assertEqual(self.app.work.records()[-1].state,"已完成")

    def test_all_three_selectors_fit_minimum_and_default_window(self):
        for width,height in ((940,620),(1130,730)):
            self.root.geometry(f"{width}x{height}+20000+20000");self.root.update_idletasks()
            for box in (self.facets.group_box,self.facets.tag_box,self.facets.sort_box):
                left=box.winfo_rootx()-self.root.winfo_rootx()
                self.assertGreaterEqual(left,0);self.assertLessEqual(left+box.winfo_width(),width)
            self.assertGreater(self.page.table.tree.winfo_height(),70)

    def test_stale_completion_recorded_not_reported_as_current(self):
        active=threading.Event()
        done=[]
        idx=self.app.submit("synthetic prior selection","prior",lambda:active.wait(.5),lambda payload:done.append(payload),is_current=lambda:False)
        self.assertIsInstance(idx,int);self.app.set_status("新选择等待检查");active.set()
        stop=time.monotonic()+2
        while self.app.callbacks and time.monotonic()<stop:
            self.root.update();time.sleep(.005)
        self.assertFalse(self.app.callbacks);self.assertFalse(done)
        self.assertEqual(self.app.status.get(),"新选择等待检查")
        self.assertEqual(self.app.work.records()[-1].state,"已完成")

    def test_official_release_pin_and_unchanged_notice_revision(self):
        self.assertEqual((__version__,PUBLIC_VERSION),("0.2.1","0.2.1"))
        self.assertEqual(PORTABLE_URL,"https://github.com/shuzhiaa/akuma-max-l4d2/releases/download/v0.2.1/AkumaMax-0.2.1-Windows-x64.zip")
        self.assertEqual(NOTICE_REVISION,"0.2.0")
        with patch("webbrowser.open",return_value=True) as op:
            self.app.open_link(STEAM_FRIENDS_URL+"?other=1");op.assert_not_called()
            self.app.open_link("https://steamcommunity.com/linkfilter/?url=https://example.invalid/");op.assert_not_called()
            self.app.open_link(STEAM_FRIENDS_URL);op.assert_called_once_with(STEAM_FRIENDS_URL,new=2)
