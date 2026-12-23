"""Release notes are local UI, never a service request or a blocking smoke prompt."""
from __future__ import annotations

import gc
import tempfile
import time
import tkinter as tk
import unittest
from pathlib import Path
from unittest.mock import patch

from akuma_max import PUBLIC_VERSION, __author__, __version__
from akuma_max.__main__ import main, smoke
from akuma_max.notice import NOTES, NOTICE_REVISION
from akuma_max.state import Preferences, load_preferences, save_preferences, read_notice_revision, write_notice_revision
from akuma_max.ui import Workspace


class NoticeTests(unittest.TestCase):
    def setUp(self):
        gc.collect()
        self.addCleanup(gc.collect)
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.profile = Path(self.temp.name)/"profile"
        self._tk = tk.Tk
        self._top = tk.Toplevel
        # Window objects are real; alpha zero prevents interference with the user's desktop.
        def invisible_top(*args, **kwargs):
            win = self._top(*args, **kwargs)
            win.withdraw()
            win.attributes("-alpha", 0)
            return win
        self.enterContext(patch("akuma_max.notice.tk.Toplevel",side_effect=invisible_top))

    def root(self):
        try:
            root = self._tk()
        except tk.TclError as exc:
            self.skipTest("A Tk display is required: " + str(exc))
        root.withdraw()
        root.overrideredirect(True)
        root.attributes("-alpha",0)
        root.geometry("940x620+20000+20000")
        return root

    def workspace(self):
        root = self.root()
        app = Workspace(root,self.profile)
        root.deiconify()
        root.update()
        return root, app

    def test_actual_normal_entry_first_then_second_launch(self):
        seen = []
        def launch():
            def capture(root, profile):
                app = Workspace(root,profile)
                expect_intro = read_notice_revision(app.data) != NOTICE_REVISION
                deadline = time.monotonic()+3
                def inspect():
                    notice = app.notice
                    if expect_intro and notice is None and time.monotonic()<deadline:
                        root.after(25,inspect)
                        return
                    seen.append(None if notice is None else (notice.signature.cget("text"),
                        notice.body.get("1.0","end-1c"), notice.ok.cget("text")))
                    if notice:
                        notice.ok.invoke()
                    app.close()
                root.after(170,inspect)
                return app
            def start():
                r=self.root()
                r.deiconify()
                return r
            with patch("tkinter.Tk", side_effect=start), patch("akuma_max.ui.Workspace",side_effect=capture), patch("socket.getaddrinfo", side_effect=AssertionError("network")), patch("socket.socket", side_effect=AssertionError("network")):
                self.assertEqual(main(["--data-dir",str(self.profile)]),0)
        launch()
        self.assertIsNotNone(seen[0])
        author, body, button = seen[0]
        self.assertEqual(__author__,"树枝哥A（B站）")
        self.assertIn(__author__,author)
        self.assertIn(__version__,author)
        self.assertEqual(button,"我知道了")
        for heading, copy in NOTES:
            self.assertIn(heading,body)
            self.assertIn(copy,body)
        self.assertEqual(read_notice_revision(self.profile),NOTICE_REVISION)
        self.assertFalse((self.profile/"settings.json").exists())
        launch()
        self.assertIsNone(seen[1])

    def test_020_notice_stays_dismissed_with_current_official_download(self):
        write_notice_revision(self.profile, "0.2.0")
        root, app = self.workspace()
        try:
            app.arm_first_run_notice(); root.update()
            self.assertIsNone(app.notice)
            self.assertEqual(read_notice_revision(self.profile), "0.2.0")
            app.about_button.invoke()
            def labels(widget):
                for child in widget.winfo_children():
                    if isinstance(child, tk.Label):
                        yield str(child.cget("text"))
                    yield from labels(child)
            copy = "\n".join(labels(app.notice.window))
            self.assertIn(f"本版便携包：GitHub v{PUBLIC_VERSION}", copy)
            self.assertNotIn("本机工程", copy)
            app.show("updates")
            self.assertIn("本项目 GitHub Releases", "\n".join(labels(app.views["updates"].frame)))
            self.assertFalse(app.work.records())
        finally:
            app.close()

    def test_prior_settings_preserved_and_sidebar_reopens_once(self):
        save_preferences(self.profile, Preferences(keywords="我的词",favorites=["127.0.0.1:27015"]))
        write_notice_revision(self.profile,"old")
        root, app = self.workspace()
        try:
            self.assertEqual(app.author_label.cget("text"),"作者：树枝哥A（B站）")
            app.arm_first_run_notice()
            app.arm_first_run_notice()
            root.update()
            first = app.notice
            self.assertIsNotNone(first)
            self.assertTrue(first.window.bind("<Escape>"))
            self.assertTrue(first.window.bind("<Return>"))
            self.assertTrue(first.window.bind("<Next>"))
            self.assertTrue(first.body.bind("<Tab>"))
            self.assertEqual(first._dismiss_key(),"break")
            p = load_preferences(self.profile)[0]
            self.assertEqual((p.keywords,p.favorites,read_notice_revision(self.profile)),("我的词",["127.0.0.1:27015"],NOTICE_REVISION))
            before=(self.profile/"settings.json").read_bytes()
            app.about_button.invoke()
            second=app.notice
            self.assertIsNotNone(second)
            app.about_button.invoke()
            self.assertIs(app.notice,second)
            self.assertEqual(second.window.cget("background"),"#191b1d")
            second.dismiss()
            self.assertEqual((self.profile/"settings.json").read_bytes(),before)
            app.arm_first_run_notice()
            root.update()
            self.assertIsNone(app.notice)
        finally:
            app.close()

    def test_write_failure_does_not_claim_to_remember_or_trap_user(self):
        root, app = self.workspace()
        try:
            app.arm_first_run_notice();root.update()
            with patch("akuma_max.ui.write_notice_revision",side_effect=OSError("fixture: read only")):
                app.notice.ok.invoke()
            self.assertIsNone(app.notice)
            self.assertFalse(self.profile.exists())
            self.assertIn("未能保存",app.status.get())
            app.arm_first_run_notice();root.update()
            self.assertIsNone(app.notice)
        finally:
            app.close()

    def test_notice_never_changes_recoverable_or_unrecognized_settings(self):
        profiles = (b"not valid JSON\r\n", b"X" * (49 * 1024),
                    b'{ "unknown_v3" : {"preserve":true}, "keywords" : "from older copy" }\r\n')
        for index, payload in enumerate(profiles):
            with self.subTest(case=index):
                self.profile = Path(self.temp.name)/f"case-{index}"
                self.profile.mkdir()
                original = self.profile/"settings.json"
                original.write_bytes(payload)
                stamp = original.stat().st_mtime_ns
                root, app = self.workspace()
                try:
                    app.arm_first_run_notice();root.update()
                    self.assertIsNotNone(app.notice)
                    app.notice.ok.invoke()
                finally:
                    app.close()
                self.assertEqual(original.read_bytes(),payload)
                self.assertEqual(original.stat().st_mtime_ns,stamp)
                self.assertEqual((self.profile/"notice-version.txt").read_bytes(),NOTICE_REVISION.encode("ascii")+b"\n")
                root, app = self.workspace()
                try:
                    app.arm_first_run_notice();root.update()
                    self.assertIsNone(app.notice)
                finally:
                    app.close()
                self.assertEqual(original.read_bytes(),payload)

    def test_document_scrolls_at_short_window_and_escape_dismisses(self):
        root,app=self.workspace()
        try:
            sheet=app.show_notice()
            sheet.window.geometry("410x345+20000+20000")
            sheet.window.update()
            start=sheet.body.yview()
            self.assertLess(start[1],1.0)
            self.assertEqual(sheet._scroll(1,"pages"),"break")
            sheet.window.update_idletasks()
            self.assertGreater(sheet.body.yview()[0],start[0])
            self.assertEqual(sheet._end(0),"break")
            self.assertEqual(sheet._dismiss_key(),"break")
            self.assertIsNone(app.notice)
        finally:
            app.close()

    def test_smoke_never_auto_opens_notice_or_creates_preferences(self):
        with patch("akuma_max.notice.Notice", side_effect=AssertionError("smoke tried to open dialog")):
            report=smoke(self.profile)
        self.assertTrue(report["ok"])
        self.assertEqual(report["network_requests"],0)
        self.assertEqual((report["version"],report["public_download_version"]),(__version__,PUBLIC_VERSION))
        self.assertEqual(len(report["pages"]),8)
        self.assertFalse(self.profile.exists())
