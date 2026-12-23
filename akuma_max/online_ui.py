"""User-triggered online views. Startup does not contact a single endpoint."""
from __future__ import annotations

import re
import tkinter as tk
from time import strftime
from tkinter import messagebox, ttk

from . import servers, workshop, translation
from .ui import Page
from .widgets import ACCENT, DIM, FIELD, FONT, MUTED, PANEL, TEXT, ReadPanel, Table, button, detail_window, field, hint, label, row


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
        self.collections = tk.BooleanVar(app.root,value=False)
        self.tag=tk.StringVar(app.root,value="全部")
        self.tags={**{"全部":""},**{f"{label} · {key}":key for key,label in workshop.STEAM_TAGS.items()}}
        self.sorts={label:k for k,label in workshop.SORTS.items()}
        self.sort=tk.StringVar(app.root,value=workshop.SORTS["default"])
        self.count = tk.StringVar(app.root, value="数据来源：Steam 创意工坊  ·  App 550")
        self.revision = 0
        r = row(self.frame)
        label(r, "关键词").pack(side="left", padx=(0,7))
        field(r,self.query,expand=True).bind("<Return>",lambda _:self.browse())
        ttk.Checkbutton(r,text="合集",variable=self.collections,command=self.sync_collection).pack(side="left",padx=5)
        button(r,"官方网页搜索 ↗",self.browse,primary=True)
        button(r,"应用内搜索",self.search)
        r=row(self.frame,pady=(3,2))
        label(r,"Steam 标签").pack(side="left",padx=(0,6))
        self.tag_box=ttk.Combobox(r,values=list(self.tags),state="readonly",textvariable=self.tag,width=18)
        self.tag_box.pack(side="left",padx=(0,9))
        label(r,"排序").pack(side="left",padx=(0,5))
        ttk.Combobox(r,values=list(self.sorts),state="readonly",textvariable=self.sort,width=32).pack(side="left")
        hint(self.frame,"筛选项只用 Steam 上真实存在的标签。合集不按成员标签推断分类；无 Web API 用户密钥可用官方网页。",pady=(3,5))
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
        self.tag_box.configure(state="disabled" if self.collections.get() else "readonly")
        if self.collections.get():
            self.tag.set("全部")

    def filters(self):
        return {"tag":"" if self.collections.get() else self.tags.get(self.tag.get(),""),
                "sort":self.sorts.get(self.sort.get(),"default")}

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
            self.table.fill(entries,"没有可显示的项目。可能没有匹配结果，或条目已隐藏/不适用于本游戏。")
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
        self.run("Steam 应用内搜索",f"search:{groups}:{options['tag']}:{options['sort']}:{text}",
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
