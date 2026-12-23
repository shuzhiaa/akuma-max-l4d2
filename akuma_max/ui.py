"""Workspace shell, portability, navigation and foreground completion dispatch."""
from __future__ import annotations

import os
import queue
import re
import tkinter as tk
import webbrowser
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from urllib.parse import urlsplit

from . import STEAM_FRIENDS_URL, PORTABLE_URL, PUBLIC_VERSION, __author__, __version__
from .jobs import WorkQueue
from .state import load_preferences, save_preferences, read_wallpaper, read_notice_revision, write_notice_revision
from .widgets import ACCENT, BG, DIM, FIELD, FONT, INK, LINE, MUTED, PANEL, RAIL, TEXT, Table, button, hint, label, row

PAGES = (
    ("servers", "联机大厅", "SERVER DIRECTORY", "查询房间与延迟，或在 Steam 好友页查看对方公开的动态。"),
    ("workshop", "创意工坊", "WORKSHOP INDEX", "使用 Steam 标签检索公开作品，保留原文并按需查看中文辅助。"),
    ("mods", "本地模组", "LOCAL ADD-ONS", "只读识别本地资源类别，查看判断依据，再决定是否修改。"),
    ("assets", "关卡图片", "MAP ARTWORK", "查看章节预览图，用自己的图片制作可还原的附加包。"),
    ("resources", "实用资源", "COMMUNITY TOOLS", "查看经过核实的社区项目；不会下载或安装外部工具。"),
    ("jobs", "操作队列", "OPERATIONS", "查看本次会话中由你发起的任务。"),
    ("updates", "更新与连接", "UPDATES & NETWORK", "按需检查本项目的 GitHub 官方发布、连接状态和可验证的便携包。"),
    ("appearance", "外观设置", "APPEARANCE", "默认使用纯色；也可以预览自己的本地壁纸。"),
)


class Workspace:
    def __init__(self, root, data_root: Path):
        self.root, self.data = root, data_root.absolute()
        self.prefs, notice = load_preferences(self.data)
        self.work = WorkQueue()
        self.callbacks = {}
        self.end_callbacks = {}
        self.current_callbacks = {}
        self.labels = {}
        self.job_sig = None
        self.poll_token = None
        self.notice = None
        self._intro_scheduled = None
        self._intro_offered = False
        self._closing = False
        self.current = ""
        self.wall_image = self.wall_view = None
        self.wall_scale = None
        self.preview_path = self.prefs.wallpaper
        self.status = tk.StringVar(root, value=notice or "就绪  ·  选择一项操作开始")
        self.game_label = tk.StringVar(root, value=self.prefs.game_dir or "尚未选择游戏目录")
        self.job_label = tk.StringVar(root, value="队列 · 0")
        root.title("Akuma Max  |  求生之路 2 工具箱")
        root.configure(bg=BG)
        root.geometry("1130x730")
        root.minsize(940, 620)
        from .widgets import themes
        themes(root)
        self.rail = tk.Frame(root, bg=RAIL, width=175)
        self.rail.pack(side="left", fill="y")
        self.rail.pack_propagate(False)
        brand = tk.Frame(self.rail, bg=RAIL)
        brand.pack(fill="x", padx=18, pady=(16, 10))
        label(brand, "A / M", color=ACCENT, bg=RAIL, size=19, bold=True).pack(anchor="w")
        label(brand, "Akuma Max", bg=RAIL, size=14, bold=True).pack(anchor="w", pady=(3, 1))
        label(brand, "求生之路 2 工具箱", color=DIM, bg=RAIL, size=9).pack(anchor="w")
        self.nav = {}
        for i, (name, title, _, _) in enumerate(PAGES):
            if i in (0, 5):
                label(self.rail, "工作台" if i == 0 else "偏好与记录", color=DIM, bg=RAIL, size=9).pack(anchor="w", padx=18, pady=(9, 3))
            b = tk.Button(self.rail, text=f"{i+1:02}    {title}", anchor="w", padx=14, pady=5,
                          bg=RAIL, fg=MUTED, activebackground=FIELD, activeforeground=ACCENT,
                          highlightthickness=1, highlightbackground=RAIL, highlightcolor=ACCENT,
                          relief="flat", bd=0, font=(FONT, 10), command=lambda k=name: self.show(k))
            b.pack(fill="x", padx=7, pady=1)
            self.nav[name] = b
        label(self.rail, f"独立版   /   v{__version__}", color=DIM, bg=RAIL, size=9).pack(side="bottom", anchor="w", padx=18, pady=15)
        self.author_label = label(self.rail, f"作者：{__author__}", bg=RAIL, color=ACCENT, size=9)
        self.author_label.pack(side="bottom", anchor="w", padx=18, pady=(2,0))
        self.about_button = tk.Button(self.rail, text="关于与使用须知", anchor="w", padx=10, pady=5, bg=RAIL,
                     fg=MUTED, activebackground=FIELD, activeforeground=ACCENT, highlightthickness=1,
                     highlightbackground=RAIL, highlightcolor=ACCENT, bd=0, relief="flat", font=(FONT, 9),
                     command=self.show_notice)
        self.about_button.pack(side="bottom", fill="x", padx=8)
        area = tk.Frame(root, bg=BG)
        area.pack(side="left", fill="both", expand=True)
        foot = tk.Frame(area, bg=RAIL)
        foot.pack(side="bottom", fill="x")
        jump = tk.Button(foot, textvariable=self.job_label, bg=RAIL, fg=ACCENT, activebackground=FIELD,
                         activeforeground=TEXT, relief="flat", bd=0, font=(FONT, 9),
                         command=lambda: self.show("jobs"))
        jump.pack(side="right", padx=13, pady=4)
        label(foot, textvariable=self.status, bg=RAIL, color=MUTED, size=9).pack(side="left", fill="x", expand=True, padx=14)
        self.canvas = tk.Canvas(area, bg=BG, bd=0, highlightthickness=0)
        self.canvas.pack(fill="both", expand=True)
        self.bg_id = self.canvas.create_image(0, 0, anchor="center")
        self.titlebox = tk.Frame(self.canvas, bg=BG, padx=8, pady=3)
        self.kicker = label(self.titlebox, "", color=ACCENT, bg=BG, size=9, bold=True)
        self.kicker.pack(anchor="w")
        self.head = label(self.titlebox, "", bg=BG, size=22, bold=True)
        self.head.pack(anchor="w")
        self.subhead = label(self.titlebox, "", color=MUTED, bg=BG, size=10)
        self.subhead.pack(anchor="w")
        self.title_id = self.canvas.create_window(16, 13, window=self.titlebox, anchor="nw")
        self.sheet = tk.Frame(self.canvas, bg=PANEL, padx=16, pady=12,
                              highlightbackground=LINE, highlightthickness=1)
        self.sheet_id = self.canvas.create_window(20, 111, window=self.sheet, anchor="nw")
        self.canvas.bind("<Configure>", self._layout)
        from .online_ui import ServersPage, WorkshopPage
        from .local_ui import ModsPage, AssetsPage
        from .updates_ui import UpdatesPage, ResourcesPage
        self.views = {k: cls(self) for k, cls in (("servers", ServersPage), ("workshop", WorkshopPage),
                     ("mods", ModsPage), ("assets", AssetsPage), ("resources", ResourcesPage), ("jobs", JobsPage), ("updates", UpdatesPage), ("appearance", AppearancePage))}
        if self.preview_path:
            try:
                self.wallpaper(self.preview_path)
            except (ValueError, OSError, tk.TclError):
                self.preview_path = ""
                self.set_status("上次的壁纸无法读取，当前使用纯色。")
        self.show("servers")
        self.poll_token = root.after(110, self._poll)
        root.protocol("WM_DELETE_WINDOW", self.close)

    def arm_first_run_notice(self):
        """Only the normal interactive entry calls this; smoke checks stay nonmodal."""
        from .notice import NOTICE_REVISION
        if self._closing or self._intro_offered or self._intro_scheduled or read_notice_revision(self.data) == NOTICE_REVISION:
            return
        def offer():
            self._intro_scheduled = None
            if not self._closing and read_notice_revision(self.data) != NOTICE_REVISION:
                self._intro_offered = True
                self.show_notice(automatic=True)
        self._intro_scheduled = self.root.after_idle(offer)

    def show_notice(self, automatic=False):
        from .notice import NOTICE_REVISION, Notice
        if self._closing:
            return None
        if self._intro_scheduled and not automatic:
            self.root.after_cancel(self._intro_scheduled)
            self._intro_scheduled = None
            self._intro_offered = True
            automatic = True
        if self.notice is not None:
            self._remember_notice = self._remember_notice or automatic
            self.notice.present()
            return self.notice
        self._remember_notice = automatic
        def dismissed():
            self.notice = None
            if not self._closing and self._remember_notice:
                try:
                    write_notice_revision(self.data, NOTICE_REVISION)
                except OSError:
                    self.set_status("提示已关闭，但标记未能保存；下次启动可能再次显示。")
                else:
                    self.set_status("已关闭使用须知，可从左侧随时再看。")
            self._remember_notice = False
            if not self._closing:
                self.about_button.focus_set()
        self.notice = Notice(self.root, dismissed, lambda:self.open_link(PORTABLE_URL))
        return self.notice

    def _layout(self, event=None):
        cw, ch = self.canvas.winfo_width(), self.canvas.winfo_height()
        top = max(98, self.titlebox.winfo_reqheight() + 23)
        self.canvas.coords(self.sheet_id, 20, top)
        self.canvas.itemconfigure(self.sheet_id, width=max(120, cw-40), height=max(120, ch-top-16))
        if self.wall_image:
            sw, sh = self.wall_image.width(), self.wall_image.height()
            scale = max(1, min(sw // max(1, cw), sh // max(1, ch)))
            if scale != self.wall_scale:
                self.wall_view = self.wall_image if scale == 1 else self.wall_image.subsample(scale, scale)
                self.canvas.itemconfigure(self.bg_id, image=self.wall_view)
                self.wall_scale = scale
            self.canvas.coords(self.bg_id, cw//2, ch//2)

    def wallpaper(self, path):
        if path:
            data, _, _ = read_wallpaper(path)
            im = tk.PhotoImage(master=self.root, data=data, format="png")
            self.wall_image, self.wall_scale = im, None
        else:
            self.canvas.itemconfigure(self.bg_id, image="")
            self.wall_image = self.wall_view = self.wall_scale = None
        self.preview_path = path
        self._layout()

    def show(self, key):
        if self.current:
            self.views[self.current].frame.pack_forget()
        self.current = key
        for name, b in self.nav.items():
            b.configure(bg="#29352f" if name == key else RAIL, fg=ACCENT if name == key else MUTED)
        _, title, kicker, sub = next(p for p in PAGES if p[0] == key)
        self.kicker.configure(text=kicker)
        self.head.configure(text=title)
        self.subhead.configure(text=sub)
        self.views[key].frame.pack(fill="both", expand=True)
        self._layout()

    def set_status(self, text):
        self.status.set(" ".join(str(text).split())[:145])

    def remember(self, **edits):
        from dataclasses import replace
        candidate = replace(self.prefs, **edits)
        try:
            save_preferences(self.data, candidate)
        except OSError as exc:
            self.set_status(f"设置未保存：{exc}")
            return False
        self.prefs = candidate
        return True

    def choose_game(self):
        folder = filedialog.askdirectory(parent=self.root, title="选择 Left 4 Dead 2 安装根目录或 left4dead2 内容目录", mustexist=True)
        if folder and self.remember(game_dir=folder):
            self.game_label.set(folder)
            for k in ("mods", "assets"):
                self.views[k].reset()
            self.set_status("目录已选择。尚未扫描或修改游戏文件。")
            return True
        return False

    def submit(self, label_text, key, action, done=lambda _: None, *, writes=False, on_end=None, is_current=None):
        try:
            idx = self.work.submit(label_text, key, action, writes)
        except ValueError as exc:
            self.set_status(exc)
            return None
        self.callbacks[idx], self.labels[idx] = done, label_text
        if is_current is not None:
            self.current_callbacks[idx] = is_current
        if on_end:
            self.end_callbacks[idx] = on_end
        self.set_status(f"已加入队列：{label_text}")
        if self.poll_token:
            self.root.after_cancel(self.poll_token)
        self.poll_token = self.root.after(12, self._poll)
        return idx

    def _poll(self):
        self.poll_token = None
        while True:
            try:
                idx, state, payload = self.work.events.get_nowait()
            except queue.Empty:
                break
            ended = self.end_callbacks.pop(idx, None)
            name = self.labels.pop(idx, "任务")
            done = self.callbacks.pop(idx, None)
            predicate = self.current_callbacks.pop(idx, None)
            current = predicate is None or predicate()
            if current and state == "已完成" and done:
                self.set_status(f"已完成：{name}")
                try:
                    done(payload)
                except Exception as exc:
                    self.set_status(f"显示结果失败：{exc}")
            elif current and state == "失败":
                self.set_status(f"{name}失败：{payload}")
            elif current and state == "已取消":
                self.set_status(f"已取消：{name}")
            if ended:
                try:
                    ended(state, payload if state == "失败" else None)
                except Exception as exc:
                    self.set_status(f"显示任务状态失败：{exc}")
        rec = self.work.records()
        sig = tuple((r.number, r.state) for r in rec)
        if self.job_sig != sig:
            self.views["jobs"].refresh(rec)
            busy = sum(r.state in {"等候中","处理中"} for r in rec)
            self.job_label.set(f"队列 · {busy}")
            self.job_sig = sig
        if self.poll_token is None and not self._closing:
            self.poll_token = self.root.after(20 if self.callbacks else 160, self._poll)

    def open_link(self, url):
        try:
            parts = urlsplit(url)
            official_release = bool(re.fullmatch(r"https://github\.com/shuzhiaa/akuma-max-l4d2/releases(?:/tag/[vV]?[0-9]{1,8}\.[0-9]{1,8}\.[0-9]{1,8})?/?", url))
            from .updates_ui import verified_resource_url
            workshop_page = (parts.scheme == "https" and parts.netloc == "steamcommunity.com"
                             and not parts.fragment and parts.path.rstrip("/") in {"/workshop/browse", "/sharedfiles/filedetails", "/workshop/filedetails"})
            if workshop_page or url == STEAM_FRIENDS_URL or official_release or url == PORTABLE_URL or verified_resource_url(url):
                if not webbrowser.open(url, new=2):
                    raise OSError("未找到默认浏览器。")
            elif os.name == "nt" and (url == "steam://open/servers" or re.fullmatch(r"steam://url/CommunityFilePage/[0-9]+", url)
                                      or re.fullmatch(r"steam://connect/(?:\[[0-9A-Fa-f:]+\]|[a-zA-Z0-9.-]+):[0-9]{1,5}", url)):
                os.startfile(url)
            else:
                raise ValueError("未识别或未获准的官方链接 / 项目地址，未打开。")
            if url == STEAM_FRIENDS_URL:
                self.set_status("已请求浏览器打开 Steam 好友页。好友和游戏动态是否可见取决于登录与隐私设置。")
            elif url == PORTABLE_URL:
                self.set_status(f"已请求浏览器下载 GitHub v{PUBLIC_VERSION} 便携包。下载完成后请核对该版 SHA256SUMS.txt。")
            else:
                self.set_status("已交给浏览器或 Steam 打开；请在对应窗口完成操作。")
        except (OSError, ValueError) as exc:
            self.set_status(f"无法打开：{exc}")

    def close(self):
        if not self.work.close():
            self.set_status("正在安全写入，请等任务完成后再关闭。")
            return
        self._closing = True
        if self._intro_scheduled:
            self.root.after_cancel(self._intro_scheduled)
            self._intro_scheduled = None
        if self.notice is not None:
            self.notice.dismiss()
        if self.poll_token:
            self.root.after_cancel(self.poll_token)
            self.poll_token = None
        self.root.destroy()


class Page:
    def __init__(self, app):
        self.app = app
        self.frame = tk.Frame(app.sheet, bg=PANEL)


class JobsPage(Page):
    def __init__(self, app):
        super().__init__(app)
        r = row(self.frame)
        label(r, "本次会话", size=12, bold=True).pack(side="left")
        button(r, "取消所选等候任务", self.cancel, side="right")
        hint(self.frame, "写入任务串行执行；已开始的写入不会被强行中断。Steam 自身的下载不在此队列。", pady=(5,4))
        self.table = Table(self.frame, [("clock","加入时间",90),("label","操作",190),("state","状态",85),("detail","说明",260)], "还没有任务。查询、扫描或确认修改后，可在这里查看进度。")
        button(row(self.frame), "查看任务详情", self.detail)

    def refresh(self, rows):
        self.table.fill([r.__dict__ for r in reversed(rows)])

    def detail(self):
        rec = self.table.selected()
        if rec:
            messagebox.showinfo(rec["label"], f'{rec["state"]}  ·  {rec["clock"]}\n{rec["detail"] or "无额外说明"}', parent=self.app.root)
        else:
            self.app.set_status("请先选择一项任务。")

    def cancel(self):
        rec = self.table.selected()
        if not rec or not self.app.work.cancel(rec["number"]):
            self.app.set_status("仅能取消尚未开始的任务。")


class AppearancePage(Page):
    def __init__(self, app):
        super().__init__(app)
        label(self.frame, "本地壁纸", size=13, bold=True).pack(anchor="w")
        hint(self.frame, "选择图片后可先在整个工作区预览。信息面板保持不透明，确保文字清楚；不会上传或改动原图。", pady=(6,12))
        self.desc = tk.StringVar(app.root, value=app.prefs.wallpaper or "当前：纯色")
        label(self.frame, textvariable=self.desc, color=ACCENT, wraplength=610).pack(anchor="w", pady=8)
        r = row(self.frame)
        button(r, "选择 PNG 预览", self.preview, primary=True)
        button(r, "保存当前预览", self.apply)
        button(r, "放弃预览", self.revert)
        button(r, "恢复默认纯色", self.reset)
        hint(self.frame, "支持本机 PNG，最多 16 MiB、1200 万像素。未保存的预览在退出后自动丢弃。", pady=(12,9))
        label(self.frame, "便携数据目录", size=12, bold=True).pack(anchor="w", pady=(13,2))
        label(self.frame, str(app.data), color=DIM, wraplength=620).pack(anchor="w")

    def preview(self):
        p = filedialog.askopenfilename(parent=self.app.root, title="选择本地壁纸", filetypes=[("PNG 图片","*.png")])
        if not p:
            return
        try:
            self.app.wallpaper(p)
            self.desc.set("预览（未保存）：" + p)
            self.app.set_status("可以切换页签查看效果，然后保存或放弃。")
        except (OSError, ValueError, tk.TclError) as exc:
            self.app.set_status(f"壁纸未更改：{exc}")

    def apply(self):
        if self.app.remember(wallpaper=self.app.preview_path):
            self.desc.set(self.app.preview_path or "当前：纯色")
            self.app.set_status("外观已保存。")

    def revert(self):
        try:
            self.app.wallpaper(self.app.prefs.wallpaper)
            self.desc.set(self.app.preview_path or "当前：纯色")
            self.app.set_status("已放弃未保存的预览。")
        except (OSError, ValueError, tk.TclError):
            self.app.wallpaper("")
            self.desc.set("已保存的壁纸不可用；现在显示纯色。")

    def reset(self):
        if self.app.remember(wallpaper=""):
            self.app.wallpaper("")
            self.desc.set("当前：纯色")
            self.app.set_status("已恢复默认纯色。")
