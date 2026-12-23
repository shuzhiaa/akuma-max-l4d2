"""User-triggered online views. Startup does not contact a single endpoint."""
from __future__ import annotations

import re
import tkinter as tk
from time import strftime
from tkinter import messagebox, ttk

from . import servers, workshop
from .ui import Page
from .widgets import ACCENT, DIM, FIELD, FONT, MUTED, PANEL, TEXT, Table, button, field, hint, label, row


class ServersPage(Page):
    def __init__(self, app):
        super().__init__(app)
        self.rows = {}
        self.directory_rows = {}
        self.directory_label = ""
        self.pending = {}
        self.address = tk.StringVar(app.root)
        self.minp = tk.StringVar(app.root, value=app.prefs.min_players)
        self.maxp = tk.StringVar(app.root, value=app.prefs.max_players)
        self.words = tk.StringVar(app.root, value=app.prefs.keywords)
        self.count = tk.StringVar(app.root)
        self.modes = {"合作战役":"campaign", "写实":"realism", "对抗":"versus", "生还":"survival", "清道夫":"scavenge", "自定义战役":"custom-campaign"}
        self.mode = tk.StringVar(app.root, value="合作战役")
        directory = row(self.frame, pady=(0,5))
        label(directory, "社区目录").pack(side="left", padx=(0,8))
        ttk.Combobox(directory, textvariable=self.mode, state="readonly", width=10,
                     values=list(self.modes)).pack(side="left", padx=(0,7))
        button(directory, "载入房间", self.community, primary=True)
        label(directory, "srcdslist  ·  非 Valve 官方，约 5 分钟更新", color=DIM, size=9).pack(side="left", padx=4)
        bar = row(self.frame)
        label(bar, "地址").pack(side="left", padx=(0,8))
        self.address_field = field(bar, self.address, expand=True)
        self.address_field.bind("<Return>", lambda _: self.query(self.address.get()))
        button(bar, "查询地址", lambda: self.query(self.address.get()))
        button(bar, "发现同 IP 端口", self.discover)
        second = row(self.frame, pady=(0,3))
        button(second, "Steam 服务器浏览器 ↗", lambda: self.app.open_link("steam://open/servers"))
        button(second, "导入地址", self.paste)
        button(second, "收藏地址", self.favorite)
        button(second, "显示收藏", self.favorites)
        hint(self.frame, "社区目录不测速。输入地址或选择房间可向单台服务器实测；「同 IP」向 Steam 查询该公网 IPv4。", pady=(2,6))
        bar = row(self.frame)
        label(bar, "人数").pack(side="left", padx=(0,5))
        field(bar, self.minp, 4)
        label(bar, "至").pack(side="left", padx=(0,6))
        field(bar, self.maxp, 4)
        label(bar, "屏蔽词").pack(side="left", padx=(0,6))
        field(bar, self.words, 18, expand=True)
        button(bar, "应用筛选", self.apply_filter)
        label(self.frame, textvariable=self.count, color=DIM, size=9).pack(anchor="w", pady=(6,0))
        self.table = Table(self.frame, [("name","房间名称",165),("map","地图",90),("people","人数 / 容量",78),
                         ("ping","延迟",62),("origin","来源",70),("address","地址",134),("time","接收时间",75)],
                         "尚未载入房间\n选择上方的「载入房间」查看社区快照，或输入已知地址实测。")
        r = row(self.frame)
        button(r, "查询所选", self.refresh_selected)
        button(r, "复制查询地址", self.copy)
        button(r, "用 Steam 连接 ↗", self.connect)
        self.refresh()

    def refresh(self):
        try:
            lo, hi = int(self.minp.get().strip() or "0"), int(self.maxp.get().strip()) if self.maxp.get().strip() else None
            if lo < 0 or (hi is not None and hi < lo):
                raise ValueError
            words = [x.strip() for x in re.split(r"[,，;；、\n]", self.words.get()) if x.strip()]
            combined = {**self.directory_rows, **self.rows}
            filtered = servers.filter_servers(list(combined.values()), lo, hi, words)
        except (ValueError, TypeError):
            self.app.set_status("人数范围无效：请输入非负整数，上限不得小于下限。")
            return False
        ready = []
        for rec in filtered:
            ping = rec.get("ping_ms")
            ready.append({**rec, "people":f'{rec["players"]} / {rec["capacity"]}',
                          "ping":f"{ping:.0f} ms" if isinstance(ping, (int, float)) else "未测",
                          "origin":"社区快照" if rec.get("source") == "srcdslist" else "单服实测"})
        ready.sort(key=lambda r: (r.get("ping_ms") is None, r["ping_ms"] if r.get("ping_ms") is not None else -r["players"]))
        unknown = [{**(self.pending[a] or {}), "address":a,"name":"待查询（未筛选）","map":"·","people":"·","ping":"·","origin":"地址","time":"·"} for a in self.pending if a not in combined]
        self.table.fill(ready+unknown, "没有符合条件的房间。可调整人数、屏蔽词后再次筛选。" if combined else None)
        self.count.set(f"目录{self.directory_label} {len(self.directory_rows)}  ·  实测 {len(self.rows)}  ·  匹配 {len(ready)}  ·  待查询 {len(unknown)}     人数口径因来源而异；屏蔽词以逗号分隔。")
        return True

    def apply_filter(self):
        if self.refresh() and self.app.remember(min_players=self.minp.get(), max_players=self.maxp.get(), keywords=self.words.get()):
            self.app.set_status("已应用并保存筛选条件。")

    def query(self, raw):
        try:
            addr = servers.normalize_address(raw)
        except (TypeError, ValueError) as exc:
            self.app.set_status(exc)
            return
        def done(result):
            key = result["address"]
            hint_row = self.directory_rows.get(key) or self.directory_rows.get(addr) or self.pending.get(addr) or {}
            if (result.get("connect_port_source") == "assumed_query_port" and hint_row.get("connect_address")
                and hint_row.get("connect_port_source") not in {"assumed_query_port", None}):
                result = {**result, "connect_address":hint_row["connect_address"],
                          "connect_port_source":hint_row["connect_port_source"]}
            self.pending.pop(addr, None)
            self.rows.pop(addr, None)
            self.rows[key] = {**result, "time":strftime("%H:%M:%S")}
            self.refresh()
            self.app.set_status(f'已测：{result["name"]}  ·  {result["ping_ms"]:.0f} ms')
        self.app.submit("查询服务器 " + addr, "server:"+addr, lambda: servers.query_server(addr), done)

    def community(self):
        mode = self.modes[self.mode.get()]
        name = self.mode.get()
        def loaded(rows):
            mark = strftime("%H:%M:%S")
            self.directory_rows = {r["address"]:{**r, "time":mark} for r in rows}
            self.directory_label = name
            self.refresh()
            self.app.set_status(f"srcdslist · {name}：{len(rows)} 个目录条目。延迟未测；此列表不是全部房间。")
        self.app.submit("载入社区房间：" + name, "community-directory", lambda: servers.community_servers(mode), loaded)

    def discover(self):
        host = self.address.get().strip()
        if not host:
            self.app.set_status("先在地址栏输入一个公网 IPv4，不带端口。")
            return
        def done(rows):
            for item in rows:
                self.pending[item["address"]] = item
            self.refresh()
            self.app.set_status(f"Steam 返回该 IP 的 {len(rows)} 个 L4D2 查询地址；选中后点击「查询所选」。")
        self.app.submit("Steam 同 IP 发现", "discovery:"+host, lambda: servers.discover_server_rows(host), done)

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
                self.pending.update(dict.fromkeys(values))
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
        self.pending.update(dict.fromkeys(self.app.prefs.favorites))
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
        self.collections = tk.BooleanVar(app.root, value=False)
        self.count = tk.StringVar(app.root, value="数据来源：Steam 创意工坊  ·  App 550")
        self.revision = 0
        r = row(self.frame)
        label(r, "关键词").pack(side="left", padx=(0,7))
        field(r, self.query, expand=True).bind("<Return>", lambda _: self.browse())
        ttk.Checkbutton(r, text="合集", variable=self.collections).pack(side="left", padx=5)
        button(r, "官方网页搜索 ↗", self.browse, primary=True)
        button(r, "应用内搜索", self.search)
        hint(self.frame, "网页搜索不需要 API Key；应用内关键词检索只在本机已配置可用的 Steam Web API 用户密钥时可用。", pady=(2,7))
        r = row(self.frame)
        label(r, "工坊 ID").pack(side="left", padx=(0,7))
        field(r, self.id, expand=True).bind("<Return>", lambda _: self.lookup(False))
        button(r, "查看物品", lambda: self.lookup(False))
        button(r, "展开合集", lambda: self.lookup(True))
        label(self.frame, textvariable=self.count, color=DIM, size=9).pack(anchor="w", pady=(7,0))
        self.table = Table(self.frame, [("title","标题",360),("id","工坊 ID",168),("app_id","游戏 ID",84)],
                            "尚未载入工坊物品。输入公开物品 / 合集的数字 ID，或打开官方网页搜索。")
        r = row(self.frame)
        button(r, "在 Steam 中查看 ↗", self.client)
        button(r, "打开所选网页 ↗", self.website)

    def browse(self):
        try:
            self.app.open_link(workshop.browse_url(self.query.get().strip(), self.collections.get()))
        except ValueError as exc:
            self.app.set_status(exc)

    def run(self, name, key, task):
        revision = self.revision + 1
        def done(rows):
            if revision != self.revision:
                return
            self.table.fill(rows, "没有项目可显示。它可能为空、已隐藏、不是本游戏的物品，或此搜索没有结果。")
            self.count.set(f"数据来源：Steam 创意工坊  ·  本次显示 {len(rows)} 项")
        if self.app.submit(name, key, task, done) is not None:
            self.revision = revision

    def lookup(self, collection):
        ident = self.id.get().strip()
        if not ident:
            self.app.set_status("请输入公开物品或合集的数字 ID。")
            return
        action = (lambda: workshop.get_collection(ident)) if collection else (lambda: [workshop.get_item(ident)])
        name = "展开 Steam 合集" if collection else "读取 Steam 物品"
        self.run(name, name+ident, action)

    def search(self):
        text, groups = self.query.get().strip(), self.collections.get()
        self.run("Steam 应用内搜索", f"search:{groups}:{text}", lambda: workshop.search_items(text, groups))

    def selected(self):
        rec = self.table.selected()
        if not rec:
            self.app.set_status("请先选择一项工坊结果。")
        return rec

    def client(self):
        rec = self.selected()
        if rec:
            self.app.open_link(workshop.steam_client_url(str(rec["id"])))

    def website(self):
        rec = self.selected()
        if rec:
            self.app.open_link(rec["url"])
