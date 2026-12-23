"""Read-only local discovery and explicitly confirmed writes."""
from __future__ import annotations

import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from . import assets, mods, translation
from .ui import Page
from .widgets import ACCENT, DIM, MUTED, PANEL, ReadPanel, Table, button, detail_window, field, hint, label, row


class LocalPage(Page):
    def __init__(self, app):
        super().__init__(app)
        r = row(self.frame)
        button(r, "选择游戏目录", app.choose_game)
        label(r, textvariable=app.game_label, color=MUTED, size=9).pack(side="left", fill="x", expand=True, padx=5)

    def game(self):
        v = self.app.prefs.game_dir
        if not v:
            self.app.set_status("先选择 Left 4 Dead 2 安装根目录或 left4dead2 内容目录。")
        return v

    def restore(self, kind, fn):
        game = self.game()
        backup_root = self.app.data / "backups" / kind
        if not game:
            return
        if not backup_root.is_dir():
            self.app.set_status("当前便携数据目录中尚无此类备份。")
            return
        path = filedialog.askopenfilename(parent=self.app.root, title="选择本工具的备份清单",
                                          initialdir=backup_root, filetypes=[("备份清单","*.json")])
        if not path:
            return
        try:
            if not Path(path).resolve(strict=True).is_relative_to(backup_root.resolve(strict=True)):
                raise ValueError("仅可选择当前工具备份目录内的清单。")
        except (ValueError, OSError) as exc:
            self.app.set_status(exc)
            return
        if messagebox.askyesno("确认还原", f"请先退出游戏。\n\n还原清单：{path}\n目标游戏目录：{game}\n\n还原会改动相应的本地文件，确认继续？", parent=self.app.root, default="no"):
            self.app.submit("还原所选备份", "restore:"+kind, lambda: fn(path, game),
                            lambda _: self.after_write(game, "备份已还原。"), writes=True)

    def after_write(self, game, text):
        if self.app.prefs.game_dir == game:
            self.scan()
        self.app.set_status(text)


class ModsPage(LocalPage):
    def __init__(self, app):
        super().__init__(app)
        r = row(self.frame, pady=(6,2))
        button(r, "只读扫描", self.scan, primary=True)
        button(r, "还原模组设置", lambda: self.restore("mods", mods.restore_mod_backup))
        hint(self.frame, "按包内的路径或资源类型识别，可同时归入多类；无依据标为「未识别」，不会照工坊标题猜测。",pady=(2,4))
        self.records=[]
        self.category=tk.StringVar(app.root,value="全部类别")
        self.find=tk.StringVar(app.root)
        self.mixed=tk.BooleanVar(app.root,value=False)
        self.total=tk.StringVar(app.root,value="等待扫描")
        bar=row(self.frame,pady=(2,2))
        label(bar,"本地分类").pack(side="left",padx=(0,5))
        self.categories=ttk.Combobox(bar,values=["全部类别"],textvariable=self.category,state="readonly",width=18)
        self.categories.pack(side="left",padx=(0,7))
        label(bar,"查找").pack(side="left",padx=(0,6))
        field(bar,self.find,expand=True)
        ttk.Checkbutton(bar,text="仅多类",variable=self.mixed,command=self.filter).pack(side="left")
        label(self.frame,textvariable=self.total,color=DIM,size=9).pack(anchor="w",pady=(3,0))
        self.table = Table(self.frame, [("name","附加包",160),("class_display","本机识别的资源",170),("kind_label","类型",80),("origin","来源",65),("state","启用记录",75)],
                           "还没有扫描结果。选择游戏目录，点击「只读扫描」。")
        r = row(self.frame)
        self.enable_button = button(r, "启用所选", lambda: self.toggle(True))
        self.disable_button = button(r, "停用所选", lambda: self.toggle(False))
        button(r, "分类依据与原路径", self.detail)
        self.table.tree.bind("<Double-1>",lambda _:self.detail())
        self.category.trace_add("write",lambda *_:self.filter())
        self.find.trace_add("write",lambda *_:self.filter())
        self.table.tree.bind("<<TreeviewSelect>>", lambda _: self.set_actions())
        self.set_actions()

    def set_actions(self):
        selected = self.table.selected() or {}
        ok = selected.get("actionable") is True and selected.get("kind") == "vpk"
        self.enable_button.configure(state="normal" if ok and selected.get("enabled") is False else "disabled")
        self.disable_button.configure(state="normal" if ok and selected.get("enabled") is True else "disabled")

    def reset(self):
        self.records=[]
        self.categories.configure(values=["全部类别"])
        self.category.set("全部类别");self.find.set("");self.mixed.set(False)
        self.table.fill([]);self.total.set("等待扫描");self.set_actions()

    def filter(self):
        selected=self.category.get()
        search=self.find.get().strip().casefold()
        shown=[]
        for rec in self.records:
            classes=rec["categories"]
            if selected!="全部类别" and selected not in classes:continue
            if self.mixed.get() and len(classes)<2:continue
            if search and search not in " ".join([str(rec["name"]),str(rec.get("author","")),*classes]).casefold():continue
            shown.append(rec)
        self.table.fill(shown,"没有符合条件的附加包。请调整类别或关键词。" if self.records else "还没有可显示的附加包；选择游戏目录后，点击「只读扫描」。")
        self.total.set(f"共 {len(self.records)} 个  ·  当前显示 {len(shown)} 个     筛选仅在内存进行，不会重新扫描或联网。")
        self.set_actions()

    def scan(self):
        game = self.game()
        if not game:
            return
        def done(values):
            if self.app.prefs.game_dir != game:
                return
            rows = [{**v, "kind_label":{"vpk":"VPK","folder":"文件夹 · 只读"}.get(v.get("kind"),"只读"), "origin":{"local":"本地","workshop":"工坊"}.get(v.get("source"), "未知"),
                     "state":{True:"已启用", False:"已停用", None:"未知"}.get(v.get("enabled"),"未知")} for v in values]
            all_labels=set()
            for rec in rows:
                raw=rec.get("categories")
                values_seen=list(dict.fromkeys(v for v in raw if isinstance(v,str) and v)) if isinstance(raw,(tuple,list)) else []
                rec["categories"]=values_seen or ["未识别"]
                rec["class_display"]="、".join(rec["categories"])
                all_labels.update(rec["categories"])
            self.records=rows
            labels=["全部类别",*sorted(all_labels)]
            self.categories.configure(values=labels)
            if self.category.get() not in labels:self.category.set("全部类别")
            self.filter()
            self.app.set_status(f"只读扫描完成：{len(rows)} 个本地附加包，分类看包内证据。")
        self.app.submit("扫描本地模组", "modscan:"+game, lambda: mods.list_mods(game), done)

    def detail(self):
        r = self.table.selected()
        if not r:
            self.app.set_status("先选择一个模组。");return None
        win,box=detail_window(self.app.root,"本地附加包 · 分类依据",width=700,height=500)
        label(box,r["name"],color=ACCENT,size=12,bold=True,wraplength=620).pack(anchor="w")
        panel=ReadPanel(box,"本机文件 · 不联网");panel.frame.pack(fill="both",expand=True,pady=(5,0))
        evidence=r.get("category_evidence") or {}
        lines=[]
        for key in r["categories"]:
            hit=evidence.get(key) if isinstance(evidence,dict) else None
            lines.append(key+("  ←  "+str(hit) if hit else "  ·  暂无可核实例证"))
        pairs=translation.annotate_terms(" ".join([str(r["name"]),*r["categories"]]))
        terms="\n".join(f"{k}  ·  {v}" for k,v in pairs)
        panel.set(f"{r['origin']} · {r['kind_label']} · {r['state']}\n作者：{r.get('author') or '未提供'}\n\n分类与包内证据\n"
                  +"\n".join(lines)+"\n\n扫描说明\n"+str(r.get("classification_note") or "按已读取的目录索引和文件类型判断；类别表示包含的资源，不保证模组用途。")
                  +"\n\n原始本地路径\n"+str(r["path"])+"\n\n本机术语提示（不是文件名翻译，不上传）\n"+(terms or "未匹配已知术语。"))
        button(row(box,pady=(5,0)),"关闭",win.destroy,side="right")
        return panel

    def toggle(self, enabled):
        item, game = self.table.selected(), self.game()
        if not game:
            return
        if not item:
            self.app.set_status("先选择要修改的模组。")
            return
        if item.get("actionable") is not True or item.get("kind") != "vpk" or item.get("enabled") is None:
            self.app.set_status("这项记录只读：不会修改文件夹、未知开关或不可安全写入的设置文件。")
            return
        if item["enabled"] == enabled:
            self.app.set_status("该模组已经是所选状态，没有写入。")
            return
        verb = "启用" if enabled else "停用"
        dest = self.app.data / "backups" / "mods"
        message = f"请先退出游戏，以免其覆盖设置。\n\n{verb}：{item['name']}\n文件：{item['path']}\n\n只修改已有启用记录，原设置会备份到：\n{dest}\n\n确认继续？"
        if messagebox.askyesno("确认修改本地模组设置", message, parent=self.app.root, default="no"):
            self.app.submit(verb+"模组", "modwrite:"+game, lambda: mods.set_mod_enabled(game, item["path"], enabled, str(dest)),
                            lambda ref: self.after_write(game, "设置已修改。备份清单："+str(ref)), writes=True)


class AssetsPage(LocalPage):
    def __init__(self, app):
        super().__init__(app)
        r = row(self.frame, pady=(6,2))
        button(r, "查找章节预览图", self.scan, primary=True)
        button(r, "还原图片备份", lambda: self.restore("assets", assets.restore_backup))
        hint(self.frame, "仅针对支持的章节预览图。替换会制作独立附加包，不覆写原版游戏包；实际显示受附加包启用状态和加载顺序影响。")
        self.table = Table(self.frame, [("label","图片",192),("size","规格",84),("id","材质标识",275)],
                           "先选择游戏目录，然后查找可处理的章节图片。")
        r = row(self.frame)
        button(r, "预览原图", self.preview)
        button(r, "选择 PNG 对比与替换", self.replace)
        hint(self.frame, "输入规格：256 × 128 的非交错、8 位 RGB 或 RGBA PNG。只使用你有权使用的图片。", pady=(4,0))

    def reset(self):
        self.table.fill([])

    def scan(self):
        game = self.game()
        if not game:
            return
        def done(values):
            if self.app.prefs.game_dir != game:
                return
            self.table.fill([{**r, "size":f'{r["width"]} × {r["height"]}'} for r in values],
                            "没有在此安装中找到受支持的章节预览图。不会猜测目标或写入文件。")
            self.app.set_status(f"检查完成：找到 {len(values)} 个章节预览目标。")
        self.app.submit("查找章节图片", "artscan:"+game, lambda: assets.list_assets(game), done)

    def chosen(self):
        record = self.table.selected()
        game = self.game()
        if not game:
            return None
        if not record:
            self.app.set_status("请先选择一个已发现的章节图片。")
            return None
        return game, record["id"]

    def preview(self):
        v = self.chosen()
        if not v:
            return
        game, ident = v
        def done(data):
            if self.app.prefs.game_dir == game:
                self.comparison(game, ident, data, None, None)
        self.app.submit("读取章节原图", "preview:"+game+ident, lambda: assets.preview_asset(game, ident), done)

    def replace(self):
        v = self.chosen()
        if not v:
            return
        game, ident = v
        path = filedialog.askopenfilename(parent=self.app.root, title="选择新的 256 × 128 章节 PNG", filetypes=[("PNG 图片","*.png")])
        if not path:
            return
        def prepare():
            plan = assets.plan_replacement(game, ident, path)
            return assets.preview_asset(game, ident), plan, assets.preview_source(path)
        def done(info):
            if self.app.prefs.game_dir == game:
                self.comparison(game, ident, info[0], info[1], (path, info[2]))
        self.app.submit("校验并准备图片对比", "artplan:"+game+ident, prepare, done)

    def comparison(self, game, ident, before, plan, source):
        top = tk.Toplevel(self.app.root)
        try:
            top.title("章节图片对比" if plan else "章节原图")
            top.transient(self.app.root)
            top.configure(bg=PANEL)
            box = tk.Frame(top, bg=PANEL, padx=16, pady=14)
            box.pack(fill="both", expand=True)
            label(box, ident, color=ACCENT, size=12, bold=True).pack(anchor="w")
            pics = row(box, pady=10)
            refs = []
            original = tk.PhotoImage(master=top, data=before, format="PPM")
            refs.append(original)
            self._picture(pics, "基础图片", original)
            if plan:
                source_path, source_ppm = source
                replacement = tk.PhotoImage(master=top, data=source_ppm, format="PPM")
                refs.append(replacement)
                self._picture(pics, "准备写入", replacement)
                backup = self.app.data / "backups" / "assets"
                label(box, f"来源：{source_path}\n目标：{plan['target']}\n备份目录：{backup}", color=MUTED, size=9, wraplength=610).pack(anchor="w")
                hint(box, "请先退出游戏。确认后，工具会验证文件、备份已有状态并写入独立附加包；需要时可从备份还原。", pady=(6,4))
                r = row(box)
                def commit():
                    if self.app.prefs.game_dir != game:
                        self.app.set_status("游戏目录已更改；请重新选择图片。")
                        top.destroy()
                        return
                    self.app.submit("备份并应用章节图片", "artwrite:"+game,
                                    lambda: assets.apply_replacement(plan, str(backup)),
                                    lambda ref: self.after_write(game, "已生成附加包。备份清单："+str(ref)), writes=True)
                    top.destroy()
                button(r, "确认：备份并写入附加包", commit, primary=True)
                button(r, "取消", top.destroy)
            else:
                button(row(box), "关闭", top.destroy)
            top.image_refs = refs
        except Exception:
            top.destroy()
            raise

    @staticmethod
    def _picture(parent, text, picture):
        cell = tk.Frame(parent, bg=PANEL)
        cell.pack(side="left", padx=(0,12))
        label(cell, text, color=DIM, size=9).pack(anchor="w")
        tk.Label(cell, image=picture, bg=PANEL, bd=0).pack()
