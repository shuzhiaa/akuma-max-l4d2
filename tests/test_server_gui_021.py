"""Offline interaction tests for the real lobby page. All data and network endpoints are fixtures."""
from __future__ import annotations

import gc
import math
import os
import statistics
import threading
import time
import tkinter as tk
import unittest
from pathlib import Path
from tkinter import ttk
from unittest.mock import patch

from akuma_max import servers
from akuma_max.state import Preferences
from akuma_max.ui import Workspace


def fixture(addr="192.0.2.10:27015", **overrides):
    row = dict(address=addr, connect_address=addr, connect_port_source="advertised",
               source="a2s", sample_kind="direct", name="Fixture", map="test_map",
               players=2, capacity=4, tags="", ping_ms=0, ping_us=250,
               received_at=time.time(), reachable=True, has_password=False)
    return {**row, **overrides}


def descendants(parent):
    for child in parent.winfo_children():
        yield child
        yield from descendants(child)


class ServerGui021(unittest.TestCase):
    def setUp(self):
        gc.collect()
        try:
            root = tk.Tk()
        except tk.TclError as exc:
            self.skipTest("A working Tk display is required: " + str(exc))
        root.withdraw()
        root.overrideredirect(True)
        root.attributes("-alpha", 0)
        self.root, self.gates = root, []
        self.addCleanup(self.dispose)
        # No real profile, account, file, browser or game is needed for these tests.
        self.enterContext(patch("akuma_max.ui.load_preferences", return_value=(Preferences(keywords=""), "")))
        self.socket = self.enterContext(patch("socket.socket", side_effect=AssertionError("unexpected socket")))
        self.dns = self.enterContext(patch("socket.getaddrinfo", side_effect=AssertionError("unexpected DNS")))
        self.browser = self.enterContext(patch("webbrowser.open", return_value=True))
        self.app = Workspace(root, Path(__file__).resolve().parent / "unused-synthetic-lobby-profile")
        self.enterContext(patch.object(self.app, "remember", return_value=True))
        self.page = self.app.views["servers"]
        root.geometry("940x620+20000+20000")
        root.deiconify()
        root.update()

    def dispose(self):
        for event in self.gates:
            event.set()
        app = getattr(self, "app", None)
        if app:
            app.close()
            app.work._thread.join(2)
        elif self.root is not None:
            self.root.destroy()
        self.app = self.root = self.page = None
        del app
        gc.collect()  # Tcl references are released on their owning thread.

    def gate(self):
        event = threading.Event()
        self.gates.append(event)
        return event

    def until(self, predicate, timeout=2.5):
        deadline = time.monotonic() + timeout
        while not predicate() and time.monotonic() < deadline:
            self.root.update()
            time.sleep(.004)
        self.assertTrue(predicate(), "Tk event/worker did not reach the expected state")

    def drain(self):
        self.until(lambda: not self.app.callbacks)

    def records(self):
        return list(self.page.table.lookup.values())

    def test_offline_open_geometry_and_friends_handoff(self):
        p = self.page
        self.app.nav["servers"].invoke()
        self.assertFalse(self.app.work.records())
        self.assertIn("尚未发起", p.feedback.get())
        self.assertTrue(p.cancel_button.instate(["disabled"]))
        for width, height in ((940, 620), (1130, 730)):
            self.root.geometry(f"{width}x{height}+20000+20000")
            self.root.update()
            left, top = p.frame.winfo_rootx(), p.frame.winfo_rooty()
            for widget in descendants(p.frame):
                if not isinstance(widget, (ttk.Button, ttk.Combobox, ttk.Checkbutton, ttk.Entry)):
                    continue
                with self.subTest(size=(width, height), widget=str(widget)):
                    self.assertTrue(widget.winfo_ismapped())
                    self.assertGreaterEqual(widget.winfo_rootx(), left)
                    self.assertGreaterEqual(widget.winfo_rooty(), top)
                    self.assertLessEqual(widget.winfo_rootx() + widget.winfo_width(), left + p.frame.winfo_width())
                    self.assertLessEqual(widget.winfo_rooty() + widget.winfo_height(), top + p.frame.winfo_height())
            self.assertGreaterEqual(p.table.tree.winfo_height(), 72)
        self.browser.assert_not_called()
        p.friends_button.invoke()
        self.browser.assert_called_once_with("https://steamcommunity.com/chat/", new=2)
        self.assertIn("不读取好友名单", p.feedback.get())
        self.assertFalse(self.app.work.records())
        self.socket.assert_not_called()
        self.dns.assert_not_called()

    def test_immediate_local_feedback_dedup_and_measured_rtt(self):
        p, entered, release = self.page, self.gate(), self.gate()
        main = threading.get_ident()
        worker = []
        data = fixture()
        def read(addr, *, cancel_event):
            worker.append((threading.get_ident(), cancel_event))
            entered.set()
            self.assertTrue(release.wait(4))
            return data
        with patch.object(servers, "query_server", side_effect=read) as fetch:
            p.address.set(data["address"])
            p.query_button.invoke()
            self.assertIn("已提交", p.feedback.get())  # No root.update() or network result was needed.
            self.assertFalse(p.cancel_button.instate(["disabled"]))
            self.assertEqual(self.records()[0]["query_state"], "pending")
            self.assertEqual(self.records()[0]["ping"], "未测")
            self.until(entered.is_set)
            p.query_button.invoke()
            self.assertIn("未重复", p.feedback.get())
            self.assertEqual(len(self.app.work.records()), 1)
            beat = []
            self.root.after(1, lambda: beat.append(True))
            self.until(lambda: bool(beat))
            self.assertFalse(release.is_set())
            self.assertNotEqual(worker[0][0], main)
            self.assertFalse(worker[0][1].is_set())
            release.set()
            self.drain()
            fetch.assert_called_once()
        row = self.records()[0]
        self.assertEqual((row["ping"], row["query_state"], row["origin"]), ("<1 ms", "ready", "单服实测"))
        self.assertEqual(row["time"], time.strftime("%H:%M:%S", time.localtime(data["received_at"])))
        self.assertTrue(p.cancel_button.instate(["disabled"]))

    def test_cancel_and_immediate_same_address_retry_ignores_late_result(self):
        p = self.page
        first, release, second, finish = (self.gate() for _ in range(4))
        tokens = []
        def read(addr, *, cancel_event):
            tokens.append(cancel_event)
            if len(tokens) == 1:
                first.set()
                self.assertTrue(release.wait(4))
                return fixture(addr, name="Discard this stale result")
            second.set()
            self.assertTrue(finish.wait(4))
            return fixture(addr, name="Chosen result", ping_us=12500, ping_ms=12)
        with patch.object(servers, "query_server", side_effect=read):
            p.address.set("192.0.2.9")
            p.query_button.invoke()
            self.until(first.is_set)
            p.cancel_button.invoke()
            self.assertTrue(tokens[0].is_set())
            self.assertIn("取消等待", p.feedback.get())
            self.assertEqual(self.records()[0]["query_state"], "cancelled")
            p.query_button.invoke()  # Same canonical key while the old call still unwinds.
            self.assertIn("已提交", p.feedback.get())
            release.set()
            self.until(second.is_set)
            self.until(lambda: len(self.app.callbacks) == 1)  # Late older completion was polled.
            self.assertFalse(p.rows)
            self.assertFalse(tokens[1].is_set())
            self.assertNotIn("Discard", self.app.status.get())
            finish.set()
            self.drain()
        self.assertEqual(self.records()[0]["name"], "Chosen result")
        self.assertEqual(len(self.records()), 1)
        self.assertEqual(len(self.app.work.records()), 2)

    def test_catalog_replacement_empty_failure_and_no_automatic_probe(self):
        p, entered, release = self.page, self.gate(), self.gate()
        first_token = []
        def directory(mode, *, cancel_event):
            if mode == "campaign":
                first_token.append(cancel_event)
                entered.set()
                self.assertTrue(release.wait(4))
                return [fixture(source="srcdslist", sample_kind="directory", name="Old catalog")]
            if mode == "survival":
                return []
            raise servers.ServerQueryError("synthetic directory timeout")
        with patch.object(servers, "community_servers", side_effect=directory) as fetch, patch.object(servers, "query_server") as probe:
            p.load_button.invoke()
            self.until(entered.is_set)
            p.load_button.invoke()
            self.assertEqual(fetch.call_count, 1)
            p.mode.set("生还")
            p.mode_box.event_generate("<<ComboboxSelected>>")
            self.root.update()
            self.assertTrue(first_token[0].is_set())
            self.assertEqual(len(self.app.work.records()), 1)  # Choosing mode itself sends nothing.
            p.load_button.invoke()
            release.set()
            self.drain()
            self.assertEqual(p.directory_label, "生还")
            self.assertFalse(self.records())
            self.assertIn("0 个", p.feedback.get())
            self.assertIn("没有返回", str(p.table.placeholder["text"]))
            p.mode.set("写实")
            p.load_button.invoke()
            self.drain()
            self.assertIn("synthetic directory timeout", p.feedback.get())
            self.assertEqual(p.directory_label, "生还")
            probe.assert_not_called()
        self.socket.assert_not_called()

    def test_available_and_rpg_are_evidence_not_guarantees(self):
        p, now = self.page, time.time()
        def catalog(i, **edits):
            return fixture(f"192.0.2.{i}:27015", source="srcdslist", sample_kind="cached", **edits)
        data = [catalog(1, name="Public", tags="RPG", received_at=now-5),
                catalog(2, name="Ordinary", received_at=now-5),
                catalog(3, players=4, capacity=4), catalog(4, has_password=True),
                catalog(5, has_password=None), catalog(6, received_at=now-550)]
        # Catalog rows must never inherit a pretend RTT, even when a fixture contains one.
        with patch.object(servers, "community_servers", return_value=data) as fetch, patch.object(servers, "query_server") as probe:
            p.load_button.invoke()
            self.drain()
            self.assertTrue(all(row["ping"] == "未测" and row["origin"] == "目录缓存" for row in self.records()))
            self.assertIn("复用目录缓存", p.feedback.get())
            self.assertEqual(self.records()[0]["time"], time.strftime("%H:%M:%S", time.localtime(self.records()[0]["received_at"])))
            p.seats_button.invoke()
            self.assertEqual({r["name"] for r in self.records()}, {"Public", "Ordinary"})
            self.assertIn("不保证", p.feedback.get())
            p.rpg_mode.set("仅有线索")
            p.rpg_box.event_generate("<<ComboboxSelected>>")
            self.root.update()
            self.assertEqual([r["name"] for r in self.records()], ["Public"])
            self.assertIn("标签", self.records()[0]["evidence"])
            p.rpg_mode.set("隐藏有线索")
            p.rpg_box.event_generate("<<ComboboxSelected>>")
            self.root.update()
            self.assertEqual([r["name"] for r in self.records()], ["Ordinary"])
            self.assertEqual(self.records()[0]["evidence"], "未见线索")
            fetch.assert_called_once()
            probe.assert_not_called()
        self.assertEqual(len(self.app.work.records()), 1)

    def test_failed_recheck_keeps_timestamp_and_loses_availability(self):
        p, data = self.page, fixture(ping_ms=16, ping_us=16150)
        p.address.set(data["address"])
        with patch.object(servers, "query_server", return_value=data):
            p.query_button.invoke()
            self.drain()
        stamp = self.records()[0]["time"]
        p.table.tree.selection_set("0")
        p.seats_button.invoke()
        self.assertEqual(len(self.records()), 1)
        with patch.object(servers, "query_server", side_effect=servers.ServerQueryError("synthetic timeout")):
            p.query_button.invoke()
            self.assertFalse(self.records(), "A pending recheck is not fresh confirmation of availability.")
            self.drain()
            self.assertFalse(self.records())
            self.assertIn("synthetic timeout", p.feedback.get())
        p.seats_button.invoke()
        row = self.records()[0]
        self.assertEqual((row["ping"], row["time"], row["query_state"]), ("上次 16 ms", stamp, "failed"))
        self.assertIn("查询失败", row["display_name"])

    def test_steam_discovery_is_one_explicit_directory_read(self):
        p = self.page
        p.address.set("127.0.0.1")
        p.discover_button.invoke()
        self.assertIn("公网 IPv4", p.feedback.get())
        self.assertFalse(self.app.work.records())
        # Provider boundary is mocked. The only value passed to the real validator is a literal.
        host, addr, connect = "1.1.1.1", "1.1.1.1:27017", "1.1.1.1:27018"
        item = dict(address=addr, connect_address=connect, connect_port_source="steam_directory",
                    source="steam_directory", ping_us=None, ping_ms=None, received_at=time.time())
        with patch.object(servers, "discover_server_rows", return_value=[item]) as directory, patch.object(servers, "query_server") as probe:
            p.address.set(host)
            p.discover_button.invoke()
            self.drain()
            directory.assert_called_once()
            self.assertEqual(directory.call_args.args, (host,))
            probe.assert_not_called()
            self.assertEqual(self.records()[0]["ping"], "未测")
            self.app.prefs.favorites = [addr]
            p.favorites()
            self.assertEqual(self.records()[0]["connect_address"], connect)
            self.assertEqual(self.records()[0]["origin"], "Steam 目录")
        self.socket.assert_not_called()
        self.dns.assert_not_called()

    def test_local_feedback_timing_while_the_queue_is_busy(self):
        # A local Tk measure: actual button invoke -> StringVar receipt / idle UI flush.
        # This is neither Internet RTT nor a physical-monitor rendering benchmark.
        p, hold, entered = self.page, self.gate(), self.gate()
        def blocker():
            entered.set()
            hold.wait(7)
        self.app.submit("synthetic unrelated operation", "test:busy", blocker)
        self.until(entered.is_set)
        write_times, receipt_ms, idle_ms = [], [], []
        trace = p.feedback.trace_add("write", lambda *_: write_times.append(time.perf_counter_ns()))
        try:
            with patch.object(servers, "query_server") as probe:
                for port in range(27025, 27037):
                    p.address.set(f"192.0.2.24:{port}")
                    write_times.clear()
                    start = time.perf_counter_ns()
                    p.query_button.invoke()
                    self.assertIn("已提交", p.feedback.get())
                    self.assertTrue(write_times)
                    receipt_ms.append((write_times[0] - start) / 1e6)
                    self.root.update_idletasks()
                    idle_ms.append((time.perf_counter_ns() - start) / 1e6)
                    p.cancel_button.invoke()
                    self.root.update_idletasks()
                probe.assert_not_called()
            hold.set()
            self.drain()
        finally:
            p.feedback.trace_remove("write", trace)
        if os.environ.get("AKUMA_UI_METRICS") == "1":
            def summary(values):
                return f"p50={statistics.median(values):.3f}ms p95={sorted(values)[math.ceil(.95 * len(values))-1]:.3f}ms"
            print(f"lobby Tk-local n={len(receipt_ms)}; status {summary(receipt_ms)}; idle {summary(idle_ms)}")


if __name__ == "__main__":
    unittest.main()
