"""User-triggered online views. Startup does not contact a single endpoint."""
from __future__ import annotations

import re
from functools import partial
from math import isfinite
from threading import Event
from time import localtime, monotonic
import tkinter as tk
from time import strftime
from tkinter import messagebox, ttk

from . import servers, workshop, translation
from .ui import Page
from .widgets import ACCENT, DIM, FIELD, FONT, MUTED, PANEL, TEXT, ReadPanel, Table, button, detail_window, field, hint, label, row


class ServersPage(Page):
    """The foreground server request is explicit, replaceable and locally observable."""

    RPG_MODES = {"不限": "any", "隐藏有线索": "exclude", "仅有线索": "only"}

    def __init__(self, app):
        super().__init__(app)
        self.rows, self.directory_rows, self.pending = {}, {}, {}
        self.directory_label = ""
        self._probe_state = {}
        self._active = None
        self._generation = 0
        self._timer = None
        self.address = tk.StringVar(app.root)
        self.minp = tk.StringVar(app.root, value=app.prefs.min_players)
        self.maxp = tk.StringVar(app.root, value=app.prefs.max_players)
        self.words = tk.StringVar(app.root, value=app.prefs.keywords)
        self.available_only = tk.BooleanVar(app.root, value=False)
        self.rpg_mode = tk.StringVar(app.root, value="不限")
        self.count = tk.StringVar(app.root)
        self.feedback = tk.StringVar(app.root, value="尚未发起查询。目录只列快照；要测延迟，请查询单个房间。")
        try:
            self._filters = self._read_filters()
        except ValueError:
            self._filters = (0, None, [])
            self.feedback.set("保存的人数范围无效，暂不按人数筛选；请更正后应用。")
        self.modes = {"合作战役": "campaign", "写实": "realism", "对抗": "versus", "生还": "survival",
                      "清道夫": "scavenge", "自定义战役": "custom-campaign"}
        self.mode = tk.StringVar(app.root, value="合作战役")
        directory = row(self.frame, pady=(0, 2))
        label(directory, "社区目录").pack(side="left", padx=(0, 8))
        self.mode_box = ttk.Combobox(directory, textvariable=self.mode, state="readonly", width=10,
                                     values=list(self.modes))
        self.mode_box.pack(side="left", padx=(0, 7))
        self.mode_box.bind("<<ComboboxSelected>>", self._mode_changed)
        self.load_button = button(directory, "载入房间", self.community, primary=True)
        self.cancel_button = button(directory, "取消查询", self.cancel_read)
        self.cancel_button.state(["disabled"])
        label(directory, "srcdslist 第三方快照 · 非实时", color=DIM, size=9).pack(side="left", padx=2)

        bar = row(self.frame)
        label(bar, "地址").pack(side="left", padx=(0, 8))
        self.address_field = field(bar, self.address, expand=True)
        self.address_field.bind("<Return>", lambda _: self.query(self.address.get()))
        self.query_button = button(bar, "查询地址", lambda: self.query(self.address.get()))
        self.discover_button = button(bar, "查询同 IP 目录", self.discover)
        bar = row(self.frame, pady=(0, 2))
        button(bar, "Steam 服务器 ↗", lambda: self.app.open_link("steam://open/servers"))
        self.friends_button = button(bar, "查看 Steam 好友动态", self.friends)
        button(bar, "导入地址", self.paste)
        button(bar, "收藏地址", self.favorite)
        button(bar, "显示收藏", self.favorites)

        bar = row(self.frame)
        label(bar, "人数").pack(side="left", padx=(0, 4))
        field(bar, self.minp, 4)
        label(bar, "至").pack(side="left", padx=(0, 4))
        field(bar, self.maxp, 4)
        label(bar, "屏蔽词").pack(side="left", padx=(0, 5))
        field(bar, self.words, 16, expand=True).bind("<Return>", lambda _: self.apply_filter())
        button(bar, "应用筛选", self.apply_filter)
        options = row(self.frame)
        self.seats_button = ttk.Checkbutton(options, text="仅看近期报有空位", variable=self.available_only,
                                            command=self._quick_filter)
        self.seats_button.pack(side="left", padx=(0, 12))
        label(options, "RPG 线索").pack(side="left", padx=(0, 4))
        self.rpg_box = ttk.Combobox(options, textvariable=self.rpg_mode, state="readonly",
                                    values=list(self.RPG_MODES), width=10)
        self.rpg_box.pack(side="left", padx=(0, 8))
        self.rpg_box.bind("<<ComboboxSelected>>", lambda _: self._quick_filter())
        button(options, "筛选说明", self.filter_help)
        label(self.frame, textvariable=self.feedback, color=ACCENT, size=9, width=1).pack(fill="x", pady=(3, 0))
        label(self.frame, textvariable=self.count, color=DIM, size=9, width=1).pack(fill="x")
        self.table = Table(self.frame, [("display_name", "房间 / 查询状态", 145), ("people", "人数 / 容量", 78),
                           ("ping", "实测延迟", 78), ("origin", "来源", 72), ("evidence", "RPG 线索", 86),
                           ("map", "地图", 82), ("address", "查询地址", 126), ("time", "样本时间", 77)],
                           "尚未载入房间\n点击「载入房间」查看第三方目录，或输入已知地址查询单服。")
        bar = row(self.frame)
        button(bar, "查询所选", self.refresh_selected)
        button(bar, "复制查询地址", self.copy)
        button(bar, "用 Steam 连接 ↗", self.connect)
        self.frame.bind("<Destroy>", self._destroyed, add="+")
        self.refresh()

    def _read_filters(self):
        lo = int(self.minp.get().strip() or "0")
        raw_hi = self.maxp.get().strip()
        hi = int(raw_hi) if raw_hi else None
        if lo < 0 or (hi is not None and hi < lo):
            raise ValueError
        words = [v.strip() for v in re.split(r"[,，;；、\n]", self.words.get()) if v.strip()]
        return lo, hi, words

    def _say(self, message):
        self.feedback.set(str(message))
        self.app.set_status(message)

    @staticmethod
    def _rtt(rec, measured):
        if measured:
            for key, scale in (("ping_us", 1000), ("ping_ms", 1)):
                n = rec.get(key)
                if type(n) in (float, int) and isfinite(n) and n >= 0:
                    ms = n / scale
                    return ("<1 ms" if ms < 1 else f"{ms:.0f} ms"), ms
        return "未测", None

    @staticmethod
    def _sample_clock(rec):
        stamp = rec.get("received_at")
        if type(stamp) in (int, float) and isfinite(stamp) and stamp > 0:
            try:
                return strftime("%H:%M:%S", localtime(stamp))
            except (OSError, OverflowError, ValueError):
                pass
        return "未知"

    def refresh(self):
        lo, hi, words = self._filters
        combined = {a: {"address": a, **(r or {})} for a, r in self.pending.items()}
        combined.update(self.directory_rows)
        combined.update(self.rows)
        samples = [{**r, "query_state": self._probe_state.get(a, r.get("query_state", "ready"))}
                   for a, r in combined.items()]
        mode = self.RPG_MODES[self.rpg_mode.get()]
        filtered = servers.filter_servers(samples, lo, hi, words, available_only=self.available_only.get(),
                                          rpg_mode=mode)
        selected = self.table.selected() or {}
        data = []
        for rec in filtered:
            a = rec["address"]
            measured = a in self.rows
            catalog = a in self.directory_rows
            source = rec.get("source")
            kind = rec.get("sample_kind")
            state = rec["query_state"]
            ping, milliseconds = self._rtt(rec, measured)
            origin = ("实测缓存" if kind == "cached" else "共享实测" if kind == "shared" else "单服实测") if measured else (
                ("目录缓存" if kind == "cached" else "社区快照") if catalog else
                "Steam 目录" if source == "steam_directory" else "候选地址")
            prefix = {"pending": "等待查询", "failed": "查询失败", "cancelled": "已取消"}.get(state)
            name = rec.get("name") or ("未返回名称" if measured or catalog else "待核实地址")
            players, capacity = rec.get("players"), rec.get("capacity")
            display_count = lambda n: str(n) if type(n) is int and n >= 0 else "?"
            people = f"{display_count(players)} / {display_count(capacity)}" if measured or catalog else "未知"
            evidence = servers.rpg_evidence(rec) or ("未见线索" if measured or catalog else "未知")
            data.append({**rec, "display_name": f"{prefix} · {name}" if prefix else name,
                         "people": people, "ping": ("上次 " if measured and prefix and milliseconds is not None else "") + ping,
                         "origin": origin, "evidence": evidence, "time": self._sample_clock(rec),
                         "_order": (milliseconds is None, milliseconds if milliseconds is not None else 0,
                                    -(players if type(players) is int else -1), a)})
        data.sort(key=lambda r: r["_order"])
        empty = "没有符合筛选的房间。可取消空位 / RPG 条件，或调整人数和屏蔽词。" if combined else (
            "该模式的目录没有返回房间。可更换模式或输入已知地址。" if self.directory_label else None)
        self.table.fill(data, empty)
        # Rows change when a query finishes; preserve a deliberate selection by address, not row index.
        for iid, rec in self.table.lookup.items():
            if rec["address"] == selected.get("address"):
                self.table.tree.selection_set(iid)
                break
        self.count.set(f"目录{(' · ' + self.directory_label) if self.directory_label else ''} {len(self.directory_rows)}"
                       f"   /   已实测 {len(self.rows)}   /   总地址 {len(combined)}   /   当前显示 {len(data)}")
        return True

    def _filter_note(self):
        if self.rpg_mode.get() == "仅有线索" and any(w.casefold() == "rpg" for w in self._filters[2]):
            return "名称含 RPG 的房间仍会被屏蔽词 RPG 排除；删去该词并应用即可查看。"
        if self.available_only.get():
            return "仅保留近期报告有空位、可达且未设密码的样本；不保证现在能加入。"
        return "仅筛选已有样本，未发起网络请求。"

    def _quick_filter(self):
        self.refresh()
        self._say(self._filter_note())

    def apply_filter(self):
        try:
            self._filters = self._read_filters()
        except ValueError:
            self._say("人数范围无效：请输入非负整数，上限不得小于下限。原筛选未改动。")
            return
        self.refresh()
        if self.app.remember(min_players=self.minp.get(), max_players=self.maxp.get(), keywords=self.words.get()):
            self._say("人数和屏蔽词已保存。" + self._filter_note())
        else:
            self.feedback.set(self.app.status.get())

    def filter_help(self):
        messagebox.showinfo("如何理解房间筛选",
            "空位：只显示近期报告可达、未设密码且人数低于容量的样本。未知、过期或最近查询失败的地址不算可用。"
            "人数因来源而异，显示空位不保证能加入。\n\n"
            "RPG：只看名称或标签的明确线索，不检查插件。未见线索不等于没有 RPG；屏蔽词仍同时生效。"
            "可用中英文逗号分隔屏蔽词。\n\n"
            "延迟：仅显示单服 A2S 请求到首个回包的耗时，不是目录加载时间。缓存复用原测量和时间。",
            parent=self.app.root)

    def _mode_changed(self, _=None):
        if self._active and self._active["kind"] == "directory" and self._active["key"] != self.mode.get():
            self.cancel_read(announce=False)
        self._say(f"已选择{self.mode.get()}；点击「载入房间」才会查询，已有列表保留。")

    def _stop_timer(self):
        if self._timer is not None:
            self.frame.after_cancel(self._timer)
            self._timer = None

    def _tick(self):
        self._timer = None
        req = self._active
        if req is None:
            return
        item = next((r for r in self.app.work.records() if r.number == req["number"]), None)
        note = {"等候中": "等候队列", "处理中": "等待结果", "已完成": "结果待显示",
                "失败": "请求已结束", "已取消": "请求已结束"}.get(getattr(item, "state", ""), "已提交")
        self.feedback.set(f"{note}：{req['label']} · 已过 {monotonic() - req['start']:.1f} 秒")
        self._timer = self.frame.after(300, self._tick)

    def _destroyed(self, event):
        if event.widget != self.frame:
            return
        self._stop_timer()
        if self._active is not None:
            self._active["event"].set()
            self._active = None
        self._generation += 1

    def cancel_read(self, announce=True):
        req = self._active
        if req is None:
            return
        self._active = None
        self._generation += 1
        req["event"].set()  # an active socket/HTTP call may still be winding down
        self.app.work.cancel(req["number"])  # drop it outright when still queued
        self._stop_timer()
        self.cancel_button.state(["disabled"])
        if req["kind"] == "probe":
            self._probe_state[req["key"]] = "cancelled"
            self.refresh()
        if announce:
            self._say("已取消等待，不会采纳这次结果。已发出的请求可能仍在结束。")

    def _submit(self, kind, key, name, fetch, apply):
        if self._active and (self._active["kind"], self._active["key"]) == (kind, key):
            self._say(f"已提交同一请求：{name}。未重复加入队列。")
            return
        self.cancel_read(announce=False)
        self._generation += 1
        generation = self._generation
        event = Event()
        current = lambda: self._generation == generation

        def done(value):
            if current():
                try:
                    message = apply(value)
                except Exception as exc:
                    self._say(f"无法显示{name}的结果：{exc}")
                    raise
                self._say(message)

        def ended(state, error):
            if not current():
                return
            self._active = None
            self._stop_timer()
            self.cancel_button.state(["disabled"])
            if state != "已完成":
                if kind == "probe":
                    self._probe_state[key] = "cancelled" if state == "已取消" else "failed"
                    self.refresh()
                self._say(f"{name}：已取消，未采用新结果。" if state == "已取消" else f"{name}失败：{error}。未更新样本。")

        # The worker captures only the backend callable, plain arguments and Event; no Tk object.
        idx = self.app.submit(name, f"lobby:{generation}:{kind}:{key}", partial(fetch, cancel_event=event),
                              done, on_end=ended, is_current=current)
        if idx is None:
            self.feedback.set(self.app.status.get())
            return
        self._active = {"kind": kind, "key": key, "label": name, "number": idx, "event": event, "start": monotonic()}
        self.cancel_button.state(["!disabled"])
        self._say(f"已提交：{name}。可取消等待；新查询会替代本次。")
        self._timer = self.frame.after(300, self._tick)
        if kind == "probe":
            self._probe_state[key] = "pending"
            self.pending.setdefault(key, None)
            self.refresh()

    def query(self, raw):
        try:
            addr = servers.normalize_address(raw)
        except (TypeError, ValueError) as exc:
            self._say(exc)
            return

        def loaded(rec):
            key = rec["address"]
            port_rows = (self.directory_rows.get(key), self.directory_rows.get(addr), self.pending.get(addr))
            hint_row = next((r for r in port_rows if r and r.get("connect_address") and
                             r.get("connect_port_source") in {"steam_directory", "community_directory", "advertised"}), None)
            if rec.get("connect_port_source") == "assumed_query_port" and hint_row:
                rec = {**rec, "connect_address": hint_row["connect_address"],
                       "connect_port_source": hint_row["connect_port_source"]}
            self.pending.pop(addr, None)
            self.rows.pop(addr, None)
            self._probe_state.pop(addr, None)
            self._probe_state[key] = "ready"
            self.rows[key] = dict(rec)
            self.refresh()
            description = {"cached": "复用此前实测", "shared": "复用同次实测"}.get(rec.get("sample_kind"), "单服实测完成")
            return f"{description}：{rec.get('name') or key}，首包延迟 {self._rtt(rec, True)[0]}。"

        self._submit("probe", addr, "单服查询 " + addr, partial(servers.query_server, addr), loaded)

    def community(self):
        name = self.mode.get()
        mode = self.modes.get(name)
        if not mode:
            self._say("请选择列表中的社区模式。")
            return

        def loaded(rows):
            self.directory_rows = {r["address"]: dict(r) for r in rows}
            self.directory_label = name
            self.refresh()
            cached = bool(rows) and all(r.get("sample_kind") == "cached" for r in rows)
            src = "复用目录缓存" if cached else "目录返回"
            return f"{name}：{src} {len(self.directory_rows)} 个条目。没有测速，也不是全部在线房间。"

        self._submit("directory", name, "社区目录 · " + name, partial(servers.community_servers, mode), loaded)

    def discover(self):
        try:
            host = servers.normalize_public_ipv4(self.address.get())
        except (TypeError, ValueError) as exc:
            self._say(exc)
            return

        def loaded(rows):
            for item in rows:
                self.pending[item["address"]] = item
            self.refresh()
            return f"Steam 目录返回 {len(rows)} 个该 IP 的 L4D2 查询地址。未扫描端口、未测延迟。"

        self._submit("steam", host, "Steam 单 IP 目录 " + host, partial(servers.discover_server_rows, host), loaded)

    def friends(self):
        self.feedback.set("好友及在玩状态由 Steam 官方聊天显示；本工具不读取好友名单或账号数据。")
        self.app.open_link("https://steamcommunity.com/chat/")

    def paste(self):
        top = tk.Toplevel(self.app.root)
        top.title("导入地址")
        top.configure(bg=PANEL)
        top.transient(self.app.root)
        box = tk.Frame(top, bg=PANEL, padx=16, pady=12)
        box.pack(fill="both", expand=True)
        hint(box, "每行一个查询地址（最多 64 个）；只添加候选地址，不发起网络查询。")
        editor = tk.Text(box, width=56, height=9, bg=FIELD, fg=TEXT, insertbackground=TEXT, font=(FONT,10))
        editor.pack(fill="both", expand=True)
        error = tk.StringVar(top)
        label(box, textvariable=error, color=ACCENT, wraplength=410).pack(anchor="w", pady=4)
        def add():
            try:
                values = servers.parse_addresses(editor.get("1.0","end-1c"))
                if not values:
                    raise ValueError("尚未输入地址。")
                for addr in values:
                    self.pending.setdefault(addr, None)
                self.refresh()
                self.app.set_status(f"已导入 {len(values)} 个候选地址，未发起网络请求。")
                top.destroy()
            except (TypeError, ValueError) as exc:
                error.set(str(exc))
        bar = row(box)
        button(bar, "导入", add, primary=True)
        button(bar, "取消", top.destroy)
        editor.focus_set()

    def picked(self):
        rec = self.table.selected()
        if not rec:
            self.app.set_status("请先在列表中选择一个房间或地址。")
        return rec

    def refresh_selected(self):
        rec = self.picked()
        if rec:
            self.query(rec["address"])

    def favorite(self):
        rec = self.table.selected()
        try:
            addr = servers.normalize_address(rec["address"] if rec else self.address.get())
        except (TypeError, ValueError) as exc:
            self.app.set_status(exc)
            return
        fav = list(self.app.prefs.favorites)
        if addr in fav:
            if not messagebox.askyesno("收藏", f"从收藏中移除 {addr}？", parent=self.app.root):
                return
            fav.remove(addr)
        elif len(fav) >= 128:
            self.app.set_status("最多可收藏 128 个地址，先移除一个。")
            return
        else:
            fav.append(addr)
        if self.app.remember(favorites=fav):
            self.app.set_status("已更新本机收藏。")

    def favorites(self):
        for addr in self.app.prefs.favorites:
            self.pending.setdefault(addr, None)
        self.refresh()
        self.app.set_status(f"收藏中的 {len(self.app.prefs.favorites)} 个地址已加入候选列表，不会自动查询。")

    def copy(self):
        rec = self.picked()
        if rec:
            self.app.root.clipboard_clear()
            self.app.root.clipboard_append(rec["address"])
            self.app.set_status("查询地址已复制。")

    def connect(self):
        rec = self.picked()
        if not rec:
            return
        addr = rec.get("connect_address")
        if not addr:
            self.app.set_status("没有已核实的游戏连接端口；请先查询或在 Steam 中连接。")
            return
        source = rec.get("connect_port_source")
        reason = {"advertised":"服务器报告的游戏端口", "community_directory":"第三方社区目录提供的端口",
                  "steam_directory":"Steam 目录提供的游戏端口"}.get(source,
                  "服务器未确认游戏端口；将尝试使用查询端口，可能无法连接")
        if messagebox.askyesno("通过 Steam 连接", f"{reason}：\n{addr}\n\n这会打开 Steam，可能启动游戏。是否继续？", parent=self.app.root, default="no"):
            self.app.open_link("steam://connect/"+addr)


class WorkshopPage(Page):
    def __init__(self, app):
        super().__init__(app)
        self.query = tk.StringVar(app.root)
        self.id = tk.StringVar(app.root)
        self.collections = tk.BooleanVar(app.root,value=False)
        self.count = tk.StringVar(app.root, value="数据来源：Steam 创意工坊  ·  App 550")
        self.revision = 0
        r = row(self.frame)
        label(r, "关键词").pack(side="left", padx=(0,7))
        field(r,self.query,expand=True).bind("<Return>",lambda _:self.browse())
        ttk.Checkbutton(r,text="合集",variable=self.collections,command=self.sync_collection).pack(side="left",padx=5)
        button(r,"官方网页搜索 ↗",self.browse,primary=True)
        button(r,"应用内搜索",self.search)
        from .workshop_filters import WorkshopFilters
        self.facets=WorkshopFilters(self.frame)
        label(self.frame,textvariable=self.facets.help,color=DIM,size=9,wraplength=665).pack(anchor="w",pady=(1,3))
        r=row(self.frame)
        label(r,"工坊 ID").pack(side="left",padx=(0,7))
        field(r,self.id,expand=True).bind("<Return>",lambda _:self.lookup(False))
        button(r,"查看物品",lambda:self.lookup(False))
        button(r,"展开合集",lambda:self.lookup(True))
        label(self.frame,textvariable=self.count,color=DIM,size=9).pack(anchor="w",pady=(6,0))
        self.table=Table(self.frame,[("title","Steam 原标题",285),("tag_display","条目自带的实际标签",215),("id","工坊 ID",140)],
                         "尚未载入工坊物品。可输入公开 ID，或使用 Steam 官方网页搜索。")
        self.table.tree.bind("<Double-1>",lambda _:self.detail())
        r=row(self.frame)
        button(r,"原文与中文辅助",self.detail,primary=True)
        button(r,"在 Steam 中查看 ↗",self.client)
        button(r,"Steam 中文页 ↗",self.website_zh)

    def sync_collection(self):
        self.facets.set_collection(self.collections.get())

    def filters(self):
        return self.facets.request_options()

    def browse(self):
        try:
            self.app.open_link(workshop.browse_url(self.query.get().strip(),self.collections.get(),**self.filters()))
        except (ValueError,workshop.WorkshopError) as exc:
            self.app.set_status(exc)

    @staticmethod
    def _known_tags(rec):
        tags=rec.get("tags",())
        return [str(t) for t in tags if isinstance(t,str) and t.strip()] if isinstance(tags,(list,tuple)) else []

    def run(self,name,key,task):
        revision=self.revision+1
        def done(rows):
            if revision != self.revision:return
            entries=[]
            for r in rows:
                tags=self._known_tags(r)
                display="、".join(workshop.STEAM_TAGS.get(t,t) for t in tags)
                entries.append({**r,"tag_display":display or "未返回"})
            self.table.fill(entries,"Steam 此次没有返回符合条件的作品；可清空已选标签或更换关键词。隐藏／其他游戏的作品不会显示。")
            self.count.set(f"数据来源：Steam 创意工坊  ·  本次显示 {len(entries)} 项")
        if self.app.submit(name,key,task,done) is not None:self.revision=revision

    def lookup(self,collection):
        ident=self.id.get().strip()
        if not ident:
            self.app.set_status("请输入公开物品或合集的数字 ID。")
            return
        action=(lambda:workshop.get_collection(ident)) if collection else (lambda:[workshop.get_item(ident)])
        name="展开 Steam 合集" if collection else "读取 Steam 物品"
        self.run(name,name+ident,action)

    def search(self):
        text,groups=self.query.get().strip(),self.collections.get()
        options=self.filters()
        self.run("Steam 应用内搜索",f"search:{groups}:{options['tags']}:{options['sort']}:{text}",
                 lambda:workshop.search_items(text,groups,**options))

    def selected(self):
        rec=self.table.selected()
        if not rec:self.app.set_status("请先选择一项工坊结果。")
        return rec

    def client(self):
        rec=self.selected()
        if rec:self.app.open_link(workshop.steam_client_url(str(rec["id"])))

    def website_zh(self):
        rec=self.selected()
        if rec:self.app.open_link(workshop.chinese_item_url(str(rec["id"])))

    def detail(self):
        row_data=self.selected()
        if not row_data:return None
        return WorkshopDetail(self.app,row_data,self._known_tags(row_data))


class WorkshopDetail:
    """Only public fields from an already loaded Workshop record can reach the translation provider."""
    def __init__(self,app,rec,tags):
        self.app=app;self.item_id=str(rec["id"])
        self.record=dict(rec)
        source_title=rec.get("original_title")
        self.title=source_title if isinstance(source_title,str) else ""
        self.description=rec["description"] if isinstance(rec.get("description"),str) else ""
        v=rec.get("visibility")
        self.can_translate=type(v) is int and v==0
        self.visibility_label="公开可列出" if self.can_translate else ("未列出 / 仅链接可见" if type(v) is int and v==3 else "未确认公开性")
        self.window,box=detail_window(app.root,"工坊作品：原文与中文辅助",width=860,height=560)
        label(box,f"Steam 创意工坊  /  {self.item_id}",color=ACCENT,size=10,bold=True).pack(anchor="w")
        hint(box,"左侧是 Steam 原始内容。右侧会说明中文来自哪里；来源缺失时不会把原文冒充译文。",pady=(3,5))
        panels=tk.Frame(box,bg=PANEL);panels.pack(fill="both",expand=True)
        panels.columnconfigure(0,weight=1,uniform="detail");panels.columnconfigure(1,weight=1,uniform="detail");panels.rowconfigure(0,weight=1)
        self.original=ReadPanel(panels,"原文 · Steam")
        self.support=ReadPanel(panels,"中文辅助")
        self.original.frame.grid(row=0,column=0,sticky="nsew",padx=(0,5))
        self.support.frame.grid(row=0,column=1,sticky="nsew",padx=(5,0))
        display_title=self.title or "（Steam 未返回原标题）"
        self.original.set(f"可见性：{self.visibility_label}\n\n标题\n{display_title}\n\n说明\n{self.description or '（Steam 未返回说明）'}\n\n实际标签\n"+("、".join(tags) or "（Steam 未返回标签）"))
        zh_title=str(rec.get("steam_title_zh") or "");zh_desc=str(rec.get("steam_description_zh") or "")
        self.steam_text=(("Steam 中文字段（不代表作者亲译）\n"+zh_title+("\n\n" if zh_title and zh_desc else "")+zh_desc)
                        if zh_title or zh_desc else "Steam 没有返回可独立显示的中文字段。")
        self.glossary=translation.annotate_terms("\n".join([self.title,self.description,*tags]))
        local="\n".join(f"{key}  ·  {value}" for key,value in self.glossary)
        self.baseline=self.steam_text+"\n\n本机术语提示（不是全文翻译）\n"+(local or "未匹配已知游戏术语，原文保持不变。")
        self.support.set(self.baseline)
        self.preview=tk.StringVar(app.root,value="仅本地显示，未调用第三方翻译。" if self.can_translate else "该条未明确公开列出，仅提供本机术语提示；不会发给翻译服务。")
        label(box,textvariable=self.preview,color=DIM,size=9,wraplength=705).pack(anchor="w",pady=(6,2))
        r=row(box)
        self.translate_btn=button(r,"用 DeepL 翻译此条…",self.online)
        if not self.can_translate:self.translate_btn.configure(state="disabled")
        button(r,"查看本机术语",lambda:self.support.set(self.baseline))
        button(r,"Steam 中文页 ↗",lambda:self.app.open_link(workshop.chinese_item_url(self.item_id)))
        button(r,"关闭",self.window.destroy,side="right")

    def online(self):
        if not self.can_translate:
            self.preview.set("可见性未确认为公开列出，第三方翻译已关闭。");return
        try:
            title,desc=translation.public_item_texts(self.record)
            host=translation.provider_host()
        except translation.TranslationError as exc:
            self.preview.set(str(exc));return
        if not (title or desc):
            self.preview.set("没有可发送的公开标题或说明。");return
        ask=(f"服务：DeepL（{host}）\n发送内容：左侧显示的本条公开 Steam 标题和说明，共 {len(title)+len(desc)} 个字符。\n\n"
             "不会发送本地文件名、游戏路径、收藏或其他条目。服务可能使用你的配额或产生费用。仅这一次，继续发送并翻译？")
        if not messagebox.askyesno("确认把这条公开文本发给 DeepL",ask,parent=self.window,default="no"):return
        def done(out):
            if not self.window.winfo_exists():return
            zh=str(out.get("title_zh") or "");body=str(out.get("description_zh") or "")
            self.support.set("DeepL 机器译文（仅供参考）\n"+(zh or "（无标题译文）")+"\n\n"+(body or "（无说明译文）")
                             +"\n\n原文仍在左侧；本次译文不写入磁盘。")
            self.preview.set("本次第三方机器翻译完成；左侧 Steam 原文未改动。")
        def ended(status,error):
            if not self.window.winfo_exists():return
            self.translate_btn.configure(state="normal")
            if status!="已完成":self.preview.set("未获得译文："+str(error or "任务已取消"))
        # A background lane must own plain data, never the detail window or its Tcl variables.
        record=dict(self.record)
        idx=self.app.submit("翻译所选公开工坊文本","translation:"+self.item_id,
                            lambda:translation.translate_public_item(record,consent=True,expected_host=host),done,on_end=ended)
        if idx is not None:
            self.translate_btn.configure(state="disabled");self.preview.set("已确认发送，正在等候 DeepL。")
