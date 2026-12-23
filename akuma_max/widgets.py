"""The application's original, neutral 'Field Notes' interface vocabulary."""
from __future__ import annotations

import tkinter as tk
from tkinter import ttk

BG = "#191b1d"
RAIL = "#141618"
PANEL = "#232629"
FIELD = "#1b1d20"
LINE = "#373b3d"
TEXT = "#f4f3ef"
MUTED = "#bdc1c1"
DIM = "#9caaa7"
ACCENT = "#a9dfc4"
INK = "#13261e"
FONT = "Microsoft YaHei UI"


def themes(root):
    style = ttk.Style(root)
    style.theme_use("clam")
    style.configure(".", background=PANEL, foreground=TEXT, font=(FONT, 10), bordercolor=LINE,
                    lightcolor=LINE, darkcolor=LINE, focuscolor=ACCENT)
    style.configure("TButton", background="#33383a", foreground=TEXT, relief="flat", padding=(12, 6),
                    borderwidth=0, focusthickness=1)
    style.map("TButton", background=[("disabled", PANEL), ("pressed", "#424c49"), ("active", "#41484a")],
              foreground=[("disabled", DIM)])
    style.configure("Key.TButton", background=ACCENT, foreground=INK)
    style.map("Key.TButton", background=[("disabled", PANEL), ("pressed", "#85bd9e"), ("active", "#c1ebd4")],
              foreground=[("disabled", DIM), ("!disabled", INK)])
    style.configure("TEntry", fieldbackground=FIELD, foreground=TEXT, insertcolor=TEXT, padding=6)
    style.configure("TCombobox", fieldbackground=FIELD, foreground=TEXT, background=LINE, padding=4, arrowsize=13)
    style.map("TCombobox", fieldbackground=[("readonly",FIELD)], foreground=[("readonly",TEXT)], selectbackground=[("readonly",FIELD)], selectforeground=[("readonly",TEXT)])
    root.option_add("*TCombobox*Listbox.background", FIELD)
    root.option_add("*TCombobox*Listbox.foreground", TEXT)
    style.configure("TCheckbutton", background=PANEL, foreground=TEXT, indicatorbackground=FIELD)
    style.map("TCheckbutton", background=[("active", PANEL)], indicatorbackground=[("selected", ACCENT)])
    style.configure("Treeview", background=PANEL, fieldbackground=PANEL, foreground=TEXT,
                    borderwidth=0, rowheight=31, font=(FONT, 10))
    style.configure("Treeview.Heading", background="#303438", foreground=MUTED, padding=(5, 4),
                    relief="flat", font=(FONT, 9, "bold"))
    style.map("Treeview", background=[("selected", "#3f594e")], foreground=[("selected", "#ffffff")])
    style.map("Treeview.Heading", background=[("active", "#3b4241")])
    style.configure("TScrollbar", background="#4a5151", troughcolor=PANEL, arrowsize=11, borderwidth=0)


def label(parent, text="", *, color=TEXT, bg=PANEL, size=10, bold=False, **other):
    return tk.Label(parent, text=text, bg=bg, fg=color, bd=0, font=(FONT, size, "bold" if bold else "normal"),
                    anchor="w", justify="left", **other)


def row(parent, *, pady=0):
    frame = tk.Frame(parent, bg=PANEL)
    frame.pack(fill="x", pady=pady)
    return frame


def hint(parent, text, *, pady=(0, 8)):
    widget = label(parent, text, color=MUTED, size=9)
    widget.pack(fill="x", pady=pady)
    def wrap(e):
        width = max(180, e.width - 4)
        if int(widget.cget("wraplength")) != width:
            widget.configure(wraplength=width)
    widget.bind("<Configure>", wrap)
    return widget


def button(parent, text, action, *, primary=False, side="left"):
    item = ttk.Button(parent, text=text, command=action, style="Key.TButton" if primary else "TButton")
    item.pack(side=side, padx=(0, 6), pady=2)
    return item


def field(parent, var, width=20, expand=False):
    item = ttk.Entry(parent, textvariable=var, width=width)
    item.pack(side="left", padx=(0, 8), pady=2, fill="x" if expand else "none", expand=expand)
    return item


class Table:
    """Virtual-free native list, stable ID -> original record, with a real empty state."""
    def __init__(self, parent, columns, empty):
        self.columns = columns
        self.box = tk.Frame(parent, bg=PANEL)
        self.box.pack(fill="both", expand=True, pady=(7, 5))
        keys = [c[0] for c in columns]
        self.tree = ttk.Treeview(self.box, columns=keys, show="headings", selectmode="browse", height=4)
        for key, name, width in columns:
            self.tree.heading(key, text=name, anchor="w")
            self.tree.column(key, width=width, minwidth=min(52, width), anchor="w", stretch=True)
        sb = ttk.Scrollbar(self.box, orient="vertical", command=self.tree.yview)
        hbar = ttk.Scrollbar(self.box, orient="horizontal", command=self.tree.xview)
        def bind_scroll(bar):
            def update(first, last):
                bar.set(first, last)
                if float(first) <= 0.000001 and float(last) >= 0.999999:
                    bar.grid_remove()
                else:
                    bar.grid()
            return update
        self.tree.configure(yscrollcommand=bind_scroll(sb), xscrollcommand=bind_scroll(hbar))
        self.tree.grid(row=0, column=0, sticky="nsew")
        sb.grid(row=0, column=1, sticky="ns")
        hbar.grid(row=1, column=0, sticky="ew")
        self.box.rowconfigure(0, weight=1)
        self.box.columnconfigure(0, weight=1)
        self.placeholder = tk.Label(self.tree, text=empty, fg=DIM, bg=PANEL, font=(FONT,10), justify="center", wraplength=520)
        self.empty = empty
        self.lookup = {}
        self.fill([])

    def fill(self, rows, empty=None):
        selected = self.selected()
        old = self.tree.get_children()
        if old:
            self.tree.delete(*old)
        self.lookup = {}
        for idx, rec in enumerate(rows):
            iid = str(idx)
            self.tree.insert("", "end", iid=iid, values=[rec.get(k, "") for k, _, _ in self.columns])
            self.lookup[iid] = rec
            if selected is not None and rec == selected:
                self.tree.selection_set(iid)
        self.placeholder.place_forget()
        if not self.lookup:
            self.placeholder.configure(text=empty or self.empty)
            self.placeholder.place(relx=.5, rely=.59, anchor="center")

    def selected(self):
        sel = self.tree.selection()
        return self.lookup.get(sel[0]) if sel else None


class ReadPanel:
    """A selectable, keyboard-scrollable dark text region for original, evidence or translated copy."""
    def __init__(self, parent, title, *, height=8):
        self.frame = tk.Frame(parent, bg=PANEL)
        label(self.frame, title, color=ACCENT, bold=True).pack(anchor="w", pady=(1,4))
        container = tk.Frame(self.frame, bg=FIELD, highlightbackground=LINE, highlightthickness=1)
        container.pack(fill="both",expand=True)
        self.text = tk.Text(container, bg=FIELD, fg=TEXT, font=(FONT,10), padx=9, pady=7,
                             wrap="word", bd=0, height=height, width=24, spacing2=1, spacing3=3,
                             highlightthickness=1, highlightbackground=FIELD, highlightcolor=ACCENT,
                             selectbackground="#425e51", selectforeground=TEXT, takefocus=True, cursor="arrow")
        sb = ttk.Scrollbar(container, orient="vertical", command=self.text.yview)
        self.text.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y");self.text.pack(side="left",fill="both",expand=True)
        self.text.bind("<Tab>", self._next)
        self.set("")

    def _next(self, _):
        self.text.tk_focusNext().focus_set()
        return "break"

    def set(self, content):
        self.text.configure(state="normal")
        self.text.delete("1.0","end")
        self.text.insert("1.0", str(content))
        self.text.configure(state="disabled")
        self.text.yview_moveto(0)


def detail_window(root, title, *, width=760, height=520):
    win=tk.Toplevel(root)
    win.title(title); win.transient(root); win.configure(bg=PANEL)
    sw,sh=win.winfo_screenwidth(),win.winfo_screenheight()
    w,h=min(width,max(440,sw-40)),min(height,max(365,sh-95))
    root.update_idletasks()
    x=max(0,min(sw-w,root.winfo_rootx()+(root.winfo_width()-w)//2))
    y=max(0,min(sh-h-44,root.winfo_rooty()+(root.winfo_height()-h)//2))
    win.geometry(f"{w}x{h}+{x}+{y}")
    win.minsize(min(w,500),min(h,360))
    win.bind("<Escape>",lambda _: win.destroy())
    box=tk.Frame(win,bg=PANEL,padx=14,pady=12)
    box.pack(fill="both",expand=True)
    return win,box
