"""Local state and keyboard-operable Tk selectors for Steam Workshop facets.

The group is navigation, not a required tag. Only checked/selected English
leaf values ever cross the adapter boundary. Changing this view is offline.
"""
from __future__ import annotations

import tkinter as tk
from tkinter import ttk

from . import workshop
from .widgets import ACCENT, FIELD, MUTED, PANEL, TEXT, button, label, row


class WorkshopFilters:
    ALL = "全部分组"
    PICK = "选择正式标签…"

    def __init__(self, parent):
        self._active = True
        self.chosen: list[str] = []
        self.group = tk.StringVar(parent, value=self.ALL)
        self.leaf = tk.StringVar(parent, value=self.PICK)
        self.sort = tk.StringVar(parent, value=workshop.SORTS["default"])
        self.summary = tk.StringVar(parent, value="未限标签 · 浏览全部物品")
        self.help = tk.StringVar(parent)
        self.families = {self.ALL: "", **{workshop.STEAM_GROUP_LABELS[key]: key for key in workshop.STEAM_TAG_GROUPS}}
        self.sorts = {caption: key for key, caption in workshop.SORTS.items()}
        self.options = {}

        toolbar = row(parent, pady=(3, 1))
        label(toolbar, "官方分组").pack(side="left", padx=(0,5))
        self.group_box = ttk.Combobox(toolbar, textvariable=self.group, values=tuple(self.families), state="readonly", width=12)
        self.group_box.pack(side="left", padx=(0,8)); self.group_box.bind("<<ComboboxSelected>>", self.refresh)
        label(toolbar, "标签").pack(side="left", padx=(0,5))
        self.tag_box = ttk.Combobox(toolbar, textvariable=self.leaf, state="readonly", width=26)
        self.tag_box.pack(side="left",fill="x",expand=True,padx=(0,8))
        self.tag_box.bind("<<ComboboxSelected>>", self.pick)
        label(toolbar, "排序").pack(side="left", padx=(0,5))
        self.sort_box = ttk.Combobox(toolbar, textvariable=self.sort, values=tuple(self.sorts), state="readonly", width=27)
        self.sort_box.pack(side="left")

        actions=row(parent,pady=(1,2))
        self.edit = tk.Menubutton(actions, text="已选标签 ▾", bg=FIELD, fg=TEXT, activebackground=FIELD, activeforeground=ACCENT,
                                  font=("Microsoft YaHei UI",9), takefocus=True, relief="flat", padx=7, pady=3)
        self.menu=tk.Menu(self.edit,tearoff=False,bg=FIELD,fg=TEXT,activebackground=PANEL,activeforeground=ACCENT)
        self.edit.configure(menu=self.menu); self.edit.pack(side="left",padx=(0,6))
        self.edit.bind("<Return>", self.open_menu)
        self.edit.bind("<space>", self.open_menu)
        self.reset_button=button(actions,"清空标签",self.clear)
        label(actions,textvariable=self.summary,color=MUTED,size=9).pack(side="left",fill="x",expand=True,padx=5)
        self.refresh()

    def refresh(self, _event=None):
        group_key=self.families.get(self.group.get(),"")
        leaves=workshop.STEAM_TAG_GROUPS.get(group_key,tuple(workshop.STEAM_TAGS))
        names="、".join(workshop.STEAM_TAGS[key] for key in leaves)
        self.help.set(("本组标签："+names if group_key else "Steam 官方分组与英文原值；选中文标签不会按民间枪名猜测。") if self._active else "合集浏览不使用成员标签；仅按关键词和排序浏览。")
        self.options={("✓ " if key in self.chosen else "")+workshop.STEAM_TAGS[key]+"  ·  "+key:key for key in leaves}
        self.tag_box.configure(values=(self.PICK,*self.options))
        self.leaf.set(self.PICK)
        self.menu.delete(0,"end")
        for key in self.chosen:
            self.menu.add_command(label="移除："+workshop.STEAM_TAGS[key]+"  ·  "+key, command=lambda k=key:self.remove(k))
        enabled=self._active and bool(self.chosen)
        self.edit.configure(state="normal" if enabled else "disabled")
        self.reset_button.configure(state="normal" if enabled else "disabled")
        if not self._active:
            self.summary.set("合集不按成员标签过滤。")
        elif not self.chosen:
            self.summary.set("分组仅导航；选标签后再搜索。")
        else:
            names="、".join(workshop.STEAM_TAGS[key] for key in self.chosen[:3])
            rest=f" 等 {len(self.chosen)} 项" if len(self.chosen)>3 else ""
            self.summary.set(f"须同时匹配：{names}{rest}")

    def pick(self, _event=None):
        key=self.options.get(self.leaf.get())
        if self._active and key:
            if key in self.chosen: self.chosen.remove(key)
            else: self.chosen.append(key)
        self.refresh()

    def remove(self, key):
        if key in self.chosen:
            self.chosen.remove(key)
        self.refresh()

    def clear(self):
        self.chosen.clear()
        self.refresh()

    def set_collection(self, is_collection):
        self._active = not is_collection
        if is_collection:
            self.chosen.clear()
            self.group.set(self.ALL)
        for control in (self.group_box,self.tag_box):
            control.configure(state="readonly" if self._active else "disabled")
        self.refresh()

    def open_menu(self,_event=None):
        if self.chosen and self._active:
            try:
                self.menu.tk_popup(self.edit.winfo_rootx(), self.edit.winfo_rooty()+self.edit.winfo_height())
            finally:
                self.menu.grab_release()
        return "break"

    def request_options(self):
        return {"tags":tuple(self.chosen) if self._active else (), "sort":self.sorts.get(self.sort.get(),"default")}
