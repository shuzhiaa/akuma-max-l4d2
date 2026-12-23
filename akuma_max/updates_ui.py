"""Official update actions and a separate curated external-resource reading list."""
from __future__ import annotations

import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from urllib.parse import urlsplit

from . import __version__, resources, updates
from .ui import Page
from .widgets import ACCENT, DIM, MUTED, PANEL, ReadPanel, Table, button, detail_window, hint, label, row


def verified_resource_url(url):
    if not isinstance(url,str) or len(url)>1100:
        return False
    try:
        dest=urlsplit(url)
        if dest.scheme != "https" or not dest.hostname or dest.username or dest.password or dest.port not in (None,443):
            return False
        if any(ord(c)<32 or c in "\\\n\r\t " for c in url):
            return False
    except (ValueError,UnicodeError):
        return False
    return any(url == item.get(k) for item in resources.RESOURCES for k in ("url","release_url","evidence_url","license_url","support_url"))


class UpdatesPage(Page):
    def __init__(self,app):
        super().__init__(app)
        self.result=None
        self.cancel_event=None
        self.progress_pair=(0,0)
        self.progress_lock=threading.Lock()
        self.tick=None
        self.summary=tk.StringVar(app.root,value="尚未检查。进入本页不会联网。")
        self.transfer=tk.StringVar(app.root,value="等待操作")
        head=row(self.frame)
        label(head,f"本机版本  {__version__}",size=13,bold=True).pack(side="left")
        label(head,"发布渠道  /  本项目 GitHub Releases",color=ACCENT,size=9).pack(side="left",padx=12)
        hint(self.frame,"只检查 shuzhiaa/akuma-max-l4d2 的官方发行版。不使用第三方下载节点，不需要 GitHub 账号或令牌。",pady=(5,8))
        bar=row(self.frame)
        self.check_button=button(bar,"检查官方更新",self.check,primary=True)
        self.probe_button=button(bar,"诊断官方连接",self.probe)
        button(bar,"打开发布页 ↗",lambda:self.app.open_link(updates.RELEASES_URL))
        self.cancel_button=button(bar,"停止当前操作",self.cancel)
        self.summary_text=label(self.frame,textvariable=self.summary,color=MUTED,size=10,wraplength=640)
        self.summary_text.pack(fill="x",pady=(7,3))
        self.table=Table(self.frame,[("name","官方服务",160),("state","连接",66),("time","响应",67),("detail","说明",320)],
                         "尚未进行连接诊断。只检测 GitHub 的固定官方服务，不会测试任意地址。")
        bott=row(self.frame)
        self.save_button=button(bott,"下载并校验便携包…",self.download)
        self.progress=ttk.Progressbar(bott, mode="determinate",maximum=100,length=120)
        self.progress.pack(side="left",padx=(5,8),fill="x",expand=True)
        label(bott,textvariable=self.transfer,color=DIM,size=9).pack(side="right")
        hint(self.frame,"保存前选择目录并确认；只有官方 SHA-256 可核对才交付文件。不会覆盖同名文件、解压、启动或安装。",pady=(5,0))
        self.buttons()

    def buttons(self):
        busy=self.cancel_event is not None
        for item in (self.check_button,self.probe_button):
            item.configure(state="disabled" if busy else "normal")
        allowed=self.result and self.result.asset is not None and self.result.state in {"current","newer"}
        self.save_button.configure(state="normal" if allowed and not busy else "disabled")
        self.cancel_button.configure(state="normal" if busy else "disabled")

    def start(self,title,key,fn,done,*,writes=False,transferring=False):
        if self.cancel_event:
            self.app.set_status("更新页已有任务；请等它结束或点击停止。")
            return
        event=threading.Event()
        def ended(state,error):
            if self.cancel_event is not event:return
            self.cancel_event=None
            if self.tick:
                self.app.root.after_cancel(self.tick);self.tick=None
            if state != "已完成":
                self.summary.set("已取消，未安装或覆盖任何文件。" if event.is_set() or state=="已取消" else "操作失败："+str(error or "未知原因"))
                self.transfer.set("已停止" if event.is_set() else state)
            self.buttons()
        idx=self.app.submit(title,key,lambda:fn(event),done,writes=writes,on_end=ended)
        if idx is not None:
            self.cancel_event=event
            self.summary.set(title+"…")
            self.transfer.set("等待 / 处理中")
            self.progress.configure(value=0)
            if transferring:
                with self.progress_lock:self.progress_pair=(0,0)
                self.tick=self.app.root.after(150,self.show_progress)
            self.buttons()

    def cancel(self):
        if self.cancel_event:
            self.cancel_event.set()
            self.summary.set("已请求停止。正在清理未完成的下载或等待当前网络调用返回。")
            self.cancel_button.configure(state="disabled")

    def check(self):
        if self.cancel_event:return
        self.result=None;self.buttons()
        def done(result):
            self.result=result
            heads={"newer":"发现可用新版","current":"已是当前稳定版","ahead":"本机版本高于当前发行版","no_release":"尚无已发布的稳定版"}
            self.summary.set(heads.get(result.state,"检查完成")+("："+result.tag if result.tag else "")+"\n"+str(result.detail))
            self.transfer.set("检查完成"); self.buttons()
        self.start("检查 GitHub 官方发行版","updates:check",lambda e:updates.check_update(__version__,cancel=e),done)

    def probe(self):
        def done(nodes):
            self.table.fill([{"name":n.name,"state":"可达" if n.ok else ("未测试" if n.latency_ms is None else "不可达"),"time":f"{n.latency_ms} ms" if n.latency_ms is not None else "未测",
                              "detail":n.detail} for n in nodes],"没有返回可显示的探测结果。")
            self.summary.set("诊断已完成。响应时间是本次 HTTPS 请求所用时间，不代表下载速度。")
            self.transfer.set("诊断完成")
        self.start("检查 GitHub 官方连接","updates:probe",lambda e:updates.probe_nodes(cancel=e),done)

    def show_progress(self):
        self.tick=None
        if not self.cancel_event:return
        with self.progress_lock:received,total=self.progress_pair
        if total>0:
            self.progress.configure(value=max(0,min(100,100*received/total)))
            self.transfer.set(f"{received/1048576:.1f} / {total/1048576:.1f} MiB")
        self.tick=self.app.root.after(150,self.show_progress)

    def download(self):
        result=self.result
        if self.cancel_event or not result or not result.asset or result.state not in {"newer","current"}:
            self.app.set_status("请先检查；仅提供有可信摘要的当前或新版 Windows 便携包。")
            return
        asset=result.asset
        folder=filedialog.askdirectory(parent=self.app.root,title="选择便携包的保存目录",mustexist=True)
        if not folder:return
        target=Path(folder)/asset.name
        msg=(f"发行版：{result.tag}\n文件：{asset.name}\n大小：{asset.size/1048576:.1f} MiB\n"
             f"保存到：{target}\n\nSHA-256（{asset.digest_source}）：\n{asset.sha256}\n\n"
             "只下载并校验 ZIP，不覆盖、不运行、不安装。摘要用于完整性核对，不是独立的作者签名。继续？")
        if not messagebox.askyesno("从 GitHub 官方发行版下载",msg,parent=self.app.root,default="no"):return
        def progress(n,total):
            with self.progress_lock:self.progress_pair=(n,total)
        def done(path):
            self.summary.set(f"已校验并保存：{path}\n程序没有解压或运行这个文件。")
            self.progress.configure(value=100);self.transfer.set("SHA-256 已核对")
        self.start("从官方 GitHub 下载并校验","updates:download",lambda e:updates.download_update(result,folder,cancel=e,progress=progress),done,writes=True,transferring=True)


class ResourcesPage(Page):
    def __init__(self,app):
        super().__init__(app)
        label(self.frame,"社区项目推荐",size=13,bold=True).pack(anchor="w")
        hint(self.frame,"核实窗口：2026-06-23 至 2026-12-23。入选依据是近半年真实发布或提交，不是星数增长榜。各项目独立维护。",pady=(5,8))
        self.table=Table(self.frame,[("name","项目",170),("kind","类型",80),("scenario","适用场景",225),("license","许可证",97),("checked","核实日期",100)],
                         "尚无通过当前核实标准的资源；不会用未经确认的项目填充列表。")
        self.table.fill(resources.RESOURCES)
        self.table.tree.bind("<Double-1>",lambda _: self.detail())
        r=row(self.frame)
        button(r,"用途、证据与许可",self.detail,primary=True)
        button(r,"打开原项目 ↗",lambda:self.open("url"))
        button(r,"官方发布或下载说明 ↗",lambda:self.open("release_url"))
        hint(self.frame,"只在你点击时打开已审核的官方 HTTPS 页面；不代下载、不安装，也不把第三方代码或素材打进本程序。",pady=(5,0))

    def selected(self):
        item=self.table.selected()
        if not item:self.app.set_status("先选择一项社区资源。")
        return item

    def open(self,field):
        item=self.selected()
        if item:
            url=item.get(field)
            if url and verified_resource_url(url): self.app.open_link(url)
            else:self.app.set_status("此项目没有已核实的单独发布页；可打开原项目查阅说明。")

    def detail(self):
        item=self.selected()
        if not item:return
        win,box=detail_window(self.app.root,item["name"],width=680,height=450)
        panel=ReadPanel(box,item["name"]);panel.frame.pack(fill="both",expand=True)
        panel.set(f"用途\n{item['purpose']}\n\n适用场景\n{item['scenario']}\n\n近期活动\n{item['updated']}  ·  {item['evidence']}\n\n许可证\n{item['license']}\n\n最近核实：{item['checked']}\n仅提供链接，不表示适用每种配置。")
        r=row(box,pady=(6,0))
        if item.get("evidence_url") and verified_resource_url(item["evidence_url"]):
            button(r,"查看原始活动证据 ↗",lambda:self.app.open_link(item["evidence_url"]))
        for key,title in (("license_url","核对许可证 ↗"),("support_url","核对游戏支持 ↗")):
            if item.get(key) and verified_resource_url(item[key]):
                button(r,title,lambda url=item[key]:self.app.open_link(url))
        button(r,"关闭",win.destroy)
