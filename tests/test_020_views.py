"""v0.2 integration through real, hidden Tk controls with only local fixtures."""
from __future__ import annotations

import datetime
import gc
import tempfile
import threading
import time
import tkinter as tk
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs,urlsplit

from akuma_max import PORTABLE_URL, PUBLIC_VERSION, __version__, mods, resources, updates, workshop
from akuma_max.ui import Workspace
from akuma_max.updates_ui import verified_resource_url


class DesktopV2(unittest.TestCase):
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
        gc.collect()  # dispose previous Tk fixtures on their owning interpreter thread
        try:self.root=tk.Tk()
        except tk.TclError as exc:self.skipTest("Tk display unavailable: "+str(exc))
        self.root.withdraw();self.root.overrideredirect(True);self.root.attributes("-alpha",0)
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base=Path(self.temp.name)
        self.app=Workspace(self.root,self.base/"empty-profile")
        self.addCleanup(self.app.close)
        self.root.geometry("940x620+20000+20000");self.root.deiconify();self.root.update()
        # Details are real offline windows, made invisible even when rendered for testing.
        real_top=tk.Toplevel
        def hidden(*args,**kw):
            win=real_top(*args,**kw);win.withdraw();win.attributes("-alpha",0)
            return win
        self.enterContext(patch("tkinter.Toplevel",side_effect=hidden))

    def drain(self):
        end=time.monotonic()+4
        while self.app.callbacks and time.monotonic()<end:
            self.root.update();time.sleep(.012)
        self.assertFalse(self.app.callbacks)

    @staticmethod
    def fixture(i="317"):
        return dict(id=i,title="Example Campaign",original_title="Example Campaign",description="Survivor Nick tests a synthetic map.",
                    tags=("Campaigns","Custom example tag"),visibility=0,app_id=550,url=f"https://steamcommunity.com/sharedfiles/filedetails/?id={i}",
                    steam_title_zh="示例战役",steam_description_zh="")

    def test_workshop_uses_only_verified_tag_values_and_separates_collections(self):
        p=self.app.views["workshop"]
        facets=p.facets
        self.assertEqual(set(facets.options.values()),set(workshop.STEAM_TAGS))
        facets.leaf.set(next(lbl for lbl,key in facets.options.items() if key=="Weapons"));facets.pick()
        p.query.set("a & b")
        p.facets.sort.set(workshop.SORTS["updated"])
        with patch.object(self.app,"open_link") as browser:
            p.browse();params=parse_qs(urlsplit(browser.call_args.args[0]).query)
            self.assertEqual(params["requiredtags[]"],["Weapons"])
            self.assertIn("a & b",str(params))
            p.collections.set(True);p.sync_collection()
            self.assertEqual(str(p.facets.tag_box.cget("state")),"disabled")
            p.browse();self.assertNotIn("requiredtags[]",parse_qs(urlsplit(browser.call_args.args[0]).query))

    def test_native_search_displays_returned_tags_not_filename_guesses(self):
        p=self.app.views["workshop"];p.query.set("test")
        with patch("akuma_max.workshop.search_items",return_value=[self.fixture()]) as remote, patch("akuma_max.translation.translate_public_item") as deepl:
            p.search();self.drain()
            remote.assert_called_once_with("test",False,tags=(),sort="default")
            self.assertEqual(p.table.lookup["0"]["tag_display"],"战役、Custom example tag")
            deepl.assert_not_called()

    def test_original_glossary_confirm_refusal_and_selected_translation(self):
        p=self.app.views["workshop"];p.table.fill([self.fixture("317"),self.fixture("318")]);p.table.tree.selection_set("0")
        with patch("akuma_max.translation.translate_public_item") as service:
            sheet=p.detail();self.root.update()
            self.assertIn("Example Campaign",sheet.original.text.get("1.0","end"))
            self.assertIn("示例战役",sheet.support.text.get("1.0","end"))
            self.assertIn("不是全文翻译",sheet.support.text.get("1.0","end"))
            service.assert_not_called()
        with patch("akuma_max.translation.provider_host",return_value="api-free.deepl.com"), patch("akuma_max.online_ui.messagebox.askyesno",return_value=False) as question, patch("akuma_max.translation.translate_public_item") as send:
            sheet.online();self.assertIn("api-free.deepl.com",question.call_args.args[1]);send.assert_not_called()
        p.table.tree.selection_set("1")
        with patch("akuma_max.translation.provider_host",return_value="api-free.deepl.com"), patch("akuma_max.online_ui.messagebox.askyesno",return_value=True), patch("akuma_max.translation.translate_public_item",return_value={"title_zh":"展示标题","description_zh":"展示译文"}) as send:
            sheet.online();self.drain()
            send.assert_called_once_with(sheet.record,consent=True,expected_host="api-free.deepl.com")
            self.assertEqual(send.call_args.args[0]["id"],"317")
            self.assertEqual(sheet.item_id,"317")
            self.assertIn("展示译文",sheet.support.text.get("1.0","end"))
            self.assertIn("Survivor Nick",sheet.original.text.get("1.0","end"))
        sheet.window.destroy()

    def test_missing_provider_does_not_queue_or_send(self):
        from akuma_max.translation import TranslationError
        p=self.app.views["workshop"];p.table.fill([self.fixture()]);p.table.tree.selection_set("0")
        sheet=p.detail()
        with patch("akuma_max.translation.provider_host",side_effect=TranslationError("未配置密钥")), patch("akuma_max.online_ui.messagebox.askyesno") as ask, patch("akuma_max.translation.translate_public_item") as send:
            sheet.online();ask.assert_not_called();send.assert_not_called()
        self.assertFalse(self.app.work.records());self.assertIn("未配置",sheet.preview.get());sheet.window.destroy()

    def test_link_only_or_unknown_never_calls_external_and_placeholder_not_sent(self):
        from akuma_max import translation
        p=self.app.views["workshop"]
        for visibility in (3,None,"0",False):
            rec={**self.fixture(),"visibility":visibility}
            p.table.fill([rec]);p.table.tree.selection_set("0");sheet=p.detail()
            self.assertEqual(str(sheet.translate_btn.cget("state")),"disabled")
            with patch("akuma_max.translation.provider_host") as host,patch("akuma_max.translation.translate_public_item") as send:
                sheet.online();host.assert_not_called();send.assert_not_called()
            self.assertIn("Survivor",sheet.original.text.get("1.0","end"))
            sheet.window.destroy()
        rec={**self.fixture(),"original_title":"","title":"APP-DISPLAY-PLACEHOLDER"}
        p.table.fill([rec]);p.table.tree.selection_set("0");sheet=p.detail()
        self.assertEqual(translation.public_item_texts(sheet.record),("",rec["description"]))
        sheet.window.destroy()

    def test_real_local_evidence_filters_are_memory_only_and_private(self):
        game=self.base/"fixture"/"left4dead2"; game.mkdir(parents=True)
        (game/"gameinfo.txt").write_text("GameInfo {}",encoding="ascii")
        addon=game/"addons"/"music-and-character"
        for path in ("models/survivors/survivor_gambler.mdl","sound/music/tank/theme.wav","addoninfo.txt"):
            f=addon/path;f.parent.mkdir(parents=True,exist_ok=True)
            f.write_bytes(b'AddonInfo { "addonTitle" "Local Fixture" }' if path=="addoninfo.txt" else b"synthetic resource")
        odd=game/"addons"/"unknown";odd.mkdir();(odd/"addoninfo.txt").write_bytes(b'AddonInfo { "addonTitle" "Unknown item" }');(odd/"readme.tmp").write_bytes(b"")
        self.app.prefs.game_dir=str(game);p=self.app.views["mods"]
        with patch("akuma_max.mods.list_mods",wraps=mods.list_mods) as scan, patch("akuma_max.translation.translate_public_item") as outside, patch("akuma_max.translation.provider_host") as provider:
            p.scan();self.drain()
            self.assertEqual(len(p.table.lookup),2)
            p.category.set("声音 · 音乐");p.mixed.set(True);p.filter()
            self.assertEqual(len(p.table.lookup),1)
            p.table.tree.selection_set("0");panel=p.detail()
            self.assertIn("survivor_gambler.mdl",panel.text.get("1.0","end"))
            self.assertIn("sound/music/tank/theme.wav",panel.text.get("1.0","end").replace("\\","/"))
            p.find.set("not-in-this-fixture");self.assertFalse(p.table.lookup)
            p.find.set("");p.mixed.set(False);p.category.set("未识别")
            self.assertEqual(len(p.table.lookup),1)
            scan.assert_called_once_with(str(game));outside.assert_not_called();provider.assert_not_called()

    def test_update_no_release_and_node_not_tested(self):
        p=self.app.views["updates"];self.app.show("updates")
        self.assertFalse(self.app.work.records());self.assertEqual(str(p.save_button.cget("state")),"disabled")
        no=updates.CheckResult("no_release","",updates.RELEASES_URL,None,"没有发布资产",18)
        with patch("akuma_max.updates.check_update",return_value=no) as api:
            p.check_button.invoke();self.drain();api.assert_called_once()
            self.assertIn("尚无",p.summary.get());self.assertEqual(str(p.save_button.cget("state")),"disabled")
        nodes=(updates.NodeStatus("API",True,"已响应",25),updates.NodeStatus("下载",False,"暂无发行包，未测试",None))
        with patch("akuma_max.updates.probe_nodes",return_value=nodes):
            p.probe_button.invoke();self.drain()
            self.assertEqual([v["state"] for v in p.table.lookup.values()],["可达","未测试"])

    def test_download_requires_verified_asset_folder_and_current_approval(self):
        p=self.app.views["updates"];self.app.show("updates")
        asset=updates.Asset(f"AkumaMax-{PUBLIC_VERSION}-Windows-x64.zip",1000,PORTABLE_URL,"1"*64,"GitHub API")
        result=updates.CheckResult("current",f"v{PUBLIC_VERSION}",updates.RELEASES_URL+f"/tag/v{PUBLIC_VERSION}",asset,"测试用资产",28)
        with patch("akuma_max.updates.check_update",return_value=result):
            p.check();self.drain()
        self.assertEqual(str(p.save_button.cget("state")),"normal")
        with patch("akuma_max.updates_ui.filedialog.askdirectory",return_value=str(self.base)), patch("akuma_max.updates_ui.messagebox.askyesno",return_value=False), patch("akuma_max.updates.download_update") as dl:
            p.save_button.invoke();dl.assert_not_called()
        with patch("akuma_max.updates_ui.filedialog.askdirectory",return_value=str(self.base)), patch("akuma_max.updates_ui.messagebox.askyesno",return_value=True) as asked,patch("akuma_max.updates.download_update",return_value=self.base/asset.name) as dl,patch("webbrowser.open") as browser:
            p.save_button.invoke();self.drain()
            self.assertIn(asset.sha256,asked.call_args.args[1])
            self.assertEqual(dl.call_args.args,(result,str(self.base)))
            self.assertIn("已校验并保存",p.summary.get());browser.assert_not_called()

    def test_cooperative_cancel_updates_queue_and_releases_controls(self):
        p=self.app.views["updates"];started=threading.Event()
        def check(*_,cancel):
            started.set();cancel.wait(2);raise updates.UpdateError("cancelled","已取消。")
        with patch("akuma_max.updates.check_update",side_effect=check):
            p.check();self.assertTrue(started.wait(1));p.cancel();self.drain()
        self.assertEqual(self.app.work.records()[-1].state,"已取消")
        self.assertIn("已取消",p.summary.get())
        self.assertEqual(str(p.check_button.cget("state")),"normal")

    def test_static_resource_scope_and_activity_provenance(self):
        now=datetime.date.fromisoformat(resources.CHECKED)
        since=datetime.date.fromisoformat(resources.WINDOW_START)
        for item in resources.RESOURCES:
            self.assertTrue(item["purpose"] and item["license"] and item["scenario"] and item["evidence"])
            date=datetime.date.fromisoformat(item["updated"])
            self.assertLessEqual(since,date);self.assertLessEqual(date,now)
            self.assertTrue(verified_resource_url(item["url"]));self.assertTrue(verified_resource_url(item["evidence_url"]))
        p=self.app.views["resources"];self.app.show("resources")
        self.assertGreaterEqual(len(p.table.lookup),3)
        self.assertFalse(self.app.work.records())
        p.table.tree.selection_set("0")
        with patch("webbrowser.open",return_value=True) as browser:
            p.open("url");browser.assert_called_once_with(resources.RESOURCES[0]["url"],new=2)
            self.app.open_link("https://github.com/example-untrusted/fake-tools/releases")
            self.assertEqual(browser.call_count,1)

    def test_blue_current_portable_link_requires_click_and_is_exact(self):
        with patch("webbrowser.open",return_value=True) as browser:
            sheet=self.app.show_notice();self.root.update()
            browser.assert_not_called()
            self.assertEqual(sheet.download_link.cget("text"),"一键下载 Windows 版（解压即用）")
            sheet.download_link.event_generate("<Button-1>",x=4,y=4)
            self.root.update()
            browser.assert_called_once_with(PORTABLE_URL,new=2)
            self.assertIn(f"GitHub v{PUBLIC_VERSION} 便携包",self.app.status.get())
            self.assertEqual(PORTABLE_URL,f"https://github.com/shuzhiaa/akuma-max-l4d2/releases/download/v{PUBLIC_VERSION}/AkumaMax-{PUBLIC_VERSION}-Windows-x64.zip")
            self.app.open_link(PORTABLE_URL+"?other=1");self.assertEqual(browser.call_count,1)
            self.assertIs(self.app.notice,sheet)
