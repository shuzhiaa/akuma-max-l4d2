"""The read-only welcome/about sheet. Closing it is not a license agreement."""
from __future__ import annotations

import tkinter as tk
from tkinter import ttk
from typing import Callable

from . import PUBLIC_VERSION, __author__, __version__
from .widgets import ACCENT, BG, DIM, FIELD, FONT, LINE, MUTED, PANEL, TEXT, label

# Update only if the message itself changes meaningfully, not for every build.
NOTICE_REVISION = "0.2.0"
NOTES = (
    ("房间数据不是实时保证", "社区目录来自非官方的 srcdslist 快照，人数可能已变化。屏蔽词只能减少不想看的 RPG 房，不能保证全部识别。"),
    ("联网和下载由你发起", "房间与工坊查询需要能访问相应服务。订阅和下载请在官方 Steam 客户端完成；本工具不会自动下载模组，也不会自动连接游戏房间。"),
    ("改模组或章节图前先退出游戏", "先核对目标，再确认写入。工具会为修改保留备份清单；想撤销时，在对应页面选「还原」。不要删除仍需使用的备份。"),
    ("翻译与软件更新要单独选择", "工坊先显示原文，本机术语提示不联网。只有确认后才把选中公开条目的标题和说明发给 DeepL。软件更新只从官方 GitHub 发布手动下载并校验，不会自动安装或运行。"),
    ("文件留在本机", "游戏目录、壁纸路径和备份保存在本机，不会自动上传游戏文件或个人路径。请勿公开 user-data 配置与备份。"),
)


class Notice:
    def __init__(self, parent, dismissed: Callable[[], None], download: Callable[[], None]):
        self.closed = False
        self._finish = dismissed
        self.window = win = tk.Toplevel(parent)
        win.withdraw()
        win.title("关于与使用须知 · Akuma Max")
        win.configure(bg=BG)
        win.transient(parent)
        win.protocol("WM_DELETE_WINDOW", self.dismiss)

        head = tk.Frame(win, bg=BG, padx=22, pady=14)
        head.pack(fill="x")
        label(head, "AKUMA MAX   /   使用指南", bg=BG, color=ACCENT, size=10, bold=True).pack(anchor="w")
        self.title = label(head, "开始使用前", bg=BG, size=21, bold=True)
        self.title.pack(anchor="w", pady=(3,2))
        self.signature = label(head, f"作者：{__author__}     ·     Akuma Max {__version__}", bg=BG, color=ACCENT, size=11, bold=True)
        self.signature.pack(anchor="w")
        label(head, "适用于《求生之路 2》的独立开源工具，非 Valve 官方出品。", bg=BG, color=MUTED, size=10, wraplength=530).pack(anchor="w", pady=(5,0))

        body = tk.Frame(win, bg=FIELD, highlightthickness=1, highlightbackground=LINE)
        body.pack(fill="both", expand=True, padx=22, pady=(0,8))
        self.body = text = tk.Text(body, wrap="word", bg=FIELD, fg=TEXT, insertbackground=ACCENT,
                       selectbackground="#415c50", selectforeground=TEXT, bd=0, relief="flat",
                       font=(FONT,10), height=9, width=40, padx=12, pady=5, spacing1=2,
                       takefocus=True, highlightthickness=1, highlightbackground=FIELD,
                       highlightcolor=ACCENT, cursor="arrow", undo=False, exportselection=False)
        scrollbar = ttk.Scrollbar(body, orient="vertical", command=text.yview)
        scrollbar.pack(side="right", fill="y", padx=(0,2), pady=2)
        text.pack(side="left", fill="both", expand=True)
        text.configure(yscrollcommand=scrollbar.set)
        text.tag_configure("heading", foreground=ACCENT, font=(FONT,10,"bold"), spacing1=7, spacing3=0)
        text.tag_configure("copy", foreground=TEXT, spacing3=3)
        for i, (heading, copy) in enumerate(NOTES, 1):
            text.insert("end",f"{i:02}   {heading}\n","heading")
            text.insert("end",copy+"\n","copy")
        text.configure(state="disabled")
        text.bind("<Tab>", lambda _: self._focus(self.ok))
        text.bind("<Shift-Tab>", lambda _: self._focus(self.download_link))
        text.bind("<ISO_Left_Tab>", lambda _: self._focus(self.download_link))
        for key, amount in (("Prior",-1),("Next",1),("Up",-1),("Down",1)):
            units = "pages" if key in ("Prior","Next") else "units"
            win.bind(f"<{key}>", lambda _, v=amount, u=units: self._scroll(v,u))
        win.bind("<Home>", lambda _: self._end(0.0))
        win.bind("<End>", lambda _: self._end(1.0))

        foot = tk.Frame(win, bg=BG, padx=22, pady=9)
        foot.pack(fill="x")
        linkbar = tk.Frame(foot,bg=BG)
        linkbar.pack(side="top",fill="x",pady=(0,6))
        self.download_link = tk.Label(linkbar,text="一键下载 Windows 版（解压即用）",bg=BG,fg="#95c9ff",cursor="hand2",
                              font=(FONT,10,"underline"),takefocus=True,highlightthickness=1,highlightbackground=BG,highlightcolor=ACCENT)
        self.download_link.pack(anchor="w")
        label(linkbar,f"本版便携包：GitHub v{PUBLIC_VERSION}。请完整解压 ZIP 并保留 _internal。",bg=BG,color=DIM,size=9,wraplength=520).pack(anchor="w")
        def follow(_=None):
            download()
            return "break"
        self.download_link.bind("<Button-1>",follow)
        self.download_link.bind("<Return>",follow)
        self.download_link.bind("<space>",follow)
        self.download_link.bind("<Tab>",lambda _:self._focus(text))
        self.download_link.bind("<Shift-Tab>",lambda _:self._focus(self.ok))
        self.ok = ttk.Button(foot, text="我知道了", style="Key.TButton", command=self.dismiss)
        self.ok.pack(side="right", padx=(12,0))
        label(foot, "本版只自动提示一次。左侧「关于与使用须知」可随时再看。", bg=BG, color=DIM, size=9, wraplength=340).pack(side="left", fill="x", expand=True)
        self.ok.bind("<Tab>", lambda _: self._focus(self.download_link))
        self.ok.bind("<Shift-Tab>", lambda _: self._focus(text))
        win.bind("<Return>", lambda _: self._dismiss_key())
        win.bind("<KP_Enter>", lambda _: self._dismiss_key())
        win.bind("<Escape>", lambda _: self._dismiss_key())

        parent.update_idletasks()
        screen_w, screen_h = win.winfo_screenwidth(), win.winfo_screenheight()
        w, h = min(620, max(320,screen_w-40)), min(625, max(340,screen_h-100))
        win.minsize(min(w,400),min(h,340))
        x = max(0,min(screen_w-w, parent.winfo_rootx()+(parent.winfo_width()-w)//2))
        y = max(0,min(screen_h-h-48,parent.winfo_rooty()+(parent.winfo_height()-h)//2))
        win.geometry(f"{w}x{h}+{x}+{y}")
        win.deiconify()
        if parent.winfo_viewable():
            win.grab_set()
        self.ok.focus_set()

    @staticmethod
    def _focus(widget):
        widget.focus_set()
        return "break"

    def _scroll(self, amount, units):
        self.body.yview_scroll(amount, units)
        return "break"

    def _end(self, value):
        self.body.yview_moveto(value)
        return "break"

    def _dismiss_key(self):
        self.dismiss()
        return "break"

    def present(self):
        self.window.lift()
        self.ok.focus_set()

    def dismiss(self):
        if self.closed:
            return
        self.closed = True
        self.window.destroy()
        self._finish()
