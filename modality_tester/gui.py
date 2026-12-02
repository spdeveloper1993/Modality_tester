"""Tkinter user interface for the Modality Connectivity Tester (modern layout)."""
from __future__ import annotations

import csv
import ctypes
import datetime as dt
import json
import os
import queue
import socket
import sys
import threading
import time
import tkinter as tk
from tkinter import filedialog, font as tkfont, messagebox, ttk
from tkinter.scrolledtext import ScrolledText

from pydicom.multival import MultiValue
from pydicom.uid import UID

from . import APP_NAME, BUILT_WITH, CREDIT, __version__
from . import net_tools  # noqa: F401  (fail fast at start-up if packaging is broken)
from .dicom_stream import status_category, status_text
from .monitor import (ALL_INTERFACES, RawCaptureMonitor, RelayMonitor, capture_interfaces,
                      capture_ip_for_host, interface_exists, local_ips)


# =========================================================================== theme
class C:
    """Colour palette."""
    BG = "#f4f6f9"          # page
    CARD = "#ffffff"
    BORDER = "#e3e7ee"
    TEXT = "#1f2933"
    MUTED = "#6b7785"
    FAINT = "#9aa5b1"
    SIDEBAR = "#18212f"
    SIDE_TEXT = "#c7d0db"
    SIDE_SEL = "#2b3a52"
    SIDE_HOVER = "#223047"
    ACCENT = "#2563eb"
    ACCENT_HOVER = "#1d4ed8"
    # (background, foreground) pairs for status
    SUCCESS = ("#e3f6ea", "#17663a")
    FAILURE = ("#fde8e8", "#a12626")
    WARNING = ("#fff4d9", "#8a5a00")
    INFO = ("#e6efff", "#1e4fb8")
    NEUTRAL = ("#eef1f5", "#4a5563")
    STATE = {"success": SUCCESS, "failure": FAILURE, "warning": WARNING, "pending": INFO,
             "info": INFO, "neutral": NEUTRAL, "running": INFO}


FONT = "Segoe UI"
ICON_FONT = "Segoe MDL2 Assets"
ICONS = {"pacs": "", "mwl": "", "log": "", "help": "",
         "settings": "", "play": "", "stop": "", "search": "",
         "details": "", "export": "", "clear": "", "check": "",
         "down": "", "up": ""}


def setup_style(root: tk.Tk) -> None:
    global ICON_FONT
    if ICON_FONT not in tkfont.families(root):
        ICON_FONT = FONT
        ICONS.update({k: "" for k in ICONS})
    root.configure(bg=C.BG)
    st = ttk.Style(root)
    st.theme_use("clam")
    st.configure(".", background=C.BG, foreground=C.TEXT, font=(FONT, 10),
                 bordercolor=C.BORDER, lightcolor=C.BORDER, darkcolor=C.BORDER,
                 troughcolor=C.BG, focuscolor=C.ACCENT)
    st.configure("Card.TFrame", background=C.CARD)
    st.configure("TLabel", background=C.BG, foreground=C.TEXT)
    st.configure("Card.TLabel", background=C.CARD, foreground=C.TEXT)
    st.configure("CardMuted.TLabel", background=C.CARD, foreground=C.MUTED, font=(FONT, 9))
    st.configure("Muted.TLabel", background=C.BG, foreground=C.MUTED, font=(FONT, 9))
    st.configure("H1.TLabel", background=C.BG, foreground=C.TEXT, font=(FONT, 16, "bold"))
    st.configure("H2.TLabel", background=C.CARD, foreground=C.TEXT, font=(FONT, 11, "bold"))
    st.configure("Sub.TLabel", background=C.BG, foreground=C.MUTED, font=(FONT, 10))
    st.configure("TButton", background="#ffffff", foreground=C.TEXT, padding=(12, 5),
                 relief="solid", borderwidth=1, bordercolor="#c5cdd8",
                 lightcolor="#ffffff", darkcolor="#c5cdd8")
    st.map("TButton", background=[("disabled", "#f3f5f8"), ("pressed", "#e4e9f0"),
                                  ("active", "#eef2f7")],
           foreground=[("disabled", C.FAINT)],
           bordercolor=[("active", "#9fb0c4")])
    st.configure("Accent.TButton", background=C.ACCENT, foreground="#ffffff",
                 bordercolor=C.ACCENT, lightcolor=C.ACCENT, darkcolor=C.ACCENT,
                 font=(FONT, 10, "bold"))
    st.map("Accent.TButton", background=[("pressed", C.ACCENT_HOVER),
                                         ("active", C.ACCENT_HOVER)])
    st.configure("Danger.TButton", background="#dc2626", foreground="#ffffff",
                 bordercolor="#dc2626", lightcolor="#dc2626", darkcolor="#dc2626",
                 font=(FONT, 10, "bold"))
    st.map("Danger.TButton", background=[("active", "#b91c1c"), ("pressed", "#b91c1c")])
    st.configure("Link.TButton", background=C.CARD, foreground=C.ACCENT, borderwidth=0,
                 padding=(4, 2), font=(FONT, 9, "bold"))
    st.map("Link.TButton", background=[("active", C.CARD)],
           foreground=[("active", C.ACCENT_HOVER)])
    st.configure("TEntry", fieldbackground="#ffffff", padding=4, bordercolor="#cfd6df")
    st.map("TEntry", bordercolor=[("focus", C.ACCENT)])
    st.configure("TCombobox", fieldbackground="#ffffff", padding=3, bordercolor="#cfd6df")
    st.configure("Card.TRadiobutton", background=C.CARD, foreground=C.TEXT)
    st.map("Card.TRadiobutton", background=[("active", C.CARD)])
    st.configure("TNotebook", background=C.CARD, borderwidth=0, tabmargins=(0, 0, 0, 0))
    st.configure("TNotebook.Tab", background=C.CARD, foreground=C.MUTED, padding=(14, 7),
                 borderwidth=0, font=(FONT, 10))
    st.map("TNotebook.Tab", background=[("selected", C.CARD)],
           foreground=[("selected", C.ACCENT)], font=[("selected", (FONT, 10, "bold"))],
           lightcolor=[("selected", C.ACCENT)], bordercolor=[("selected", C.CARD)])
    st.configure("Treeview", background=C.CARD, fieldbackground=C.CARD, foreground=C.TEXT,
                 rowheight=26, borderwidth=0, font=(FONT, 9))
    st.map("Treeview", background=[("selected", "#cfe0ff")],
           foreground=[("selected", C.TEXT)])
    st.configure("Treeview.Heading", background="#f7f9fb", foreground=C.MUTED,
                 font=(FONT, 9, "bold"), relief="flat", padding=(6, 5), borderwidth=0)
    st.map("Treeview.Heading", background=[("active", "#eef2f6")])
    st.configure("Vertical.TScrollbar", background="#dfe4ea", troughcolor=C.CARD,
                 borderwidth=0, arrowsize=12)
    st.configure("Horizontal.TScrollbar", background="#dfe4ea", troughcolor=C.CARD,
                 borderwidth=0, arrowsize=12)
    st.configure("Sash", sashthickness=6)


def card(master, padding=12) -> tk.Frame:
    """White card with a 1px border."""
    outer = tk.Frame(master, bg=C.BORDER, bd=0)
    inner = tk.Frame(outer, bg=C.CARD, bd=0, padx=padding, pady=padding)
    inner.pack(fill="both", expand=True, padx=1, pady=1)
    outer.inner = inner
    return outer


# =========================================================================== utils
def app_dir() -> str:
    """Folder that holds the exe (portable mode) or the source tree."""
    if getattr(sys, "frozen", False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def is_admin() -> bool:
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def uid_name(uid: str) -> str:
    if not uid:
        return ""
    try:
        name = UID(uid).name
        return name if name and name != uid else uid
    except Exception:
        return uid


def sval(ds, keyword: str) -> str:
    if ds is None:
        return ""
    try:
        v = ds.get(keyword, "")
        if v is None:
            return ""
        return str(v).strip()
    except Exception:
        return "?"


def sps_item(ds):
    try:
        seq = ds.get("ScheduledProcedureStepSequence")
        if seq:
            return seq[0]
    except Exception:
        pass
    return None


def fmt_date(v: str) -> str:
    if len(v) == 8 and v.isdigit():
        return f"{v[:4]}-{v[4:6]}-{v[6:]}"
    return v


def fmt_time(v: str) -> str:
    v = v.split(".")[0]
    if len(v) >= 4 and v[:4].isdigit():
        return f"{v[:2]}:{v[2:4]}" + (f":{v[4:6]}" if len(v) >= 6 else "")
    return v


def fmt_size(n: int) -> str:
    if n >= 1024 * 1024:
        return f"{n / 1048576:.1f} MB"
    if n >= 1024:
        return f"{n / 1024:.1f} KB"
    return f"{n} B"


def dump(ds) -> str:
    if ds is None:
        return "(no data set)"
    try:
        return str(ds)
    except Exception as exc:
        return f"(could not render data set: {exc})"


def matching_keys(ds) -> str:
    """Summarise the non-empty (matching) keys of a C-FIND identifier."""
    parts = []

    def walk(d):
        for elem in d:
            try:
                if elem.VR == "SQ":
                    for item in elem.value or []:
                        walk(item)
                    continue
                val = str(elem.value).strip() if elem.value not in (None, "") else ""
                if val and elem.keyword not in ("SpecificCharacterSet",
                                                "QueryRetrieveLevel"):
                    parts.append(f"{elem.keyword or elem.tag}={val}")
            except Exception:
                continue
    try:
        walk(ds)
    except Exception:
        pass
    return ", ".join(parts) if parts else "(all - no matching keys)"


def ts_now(t: float | None = None) -> str:
    return dt.datetime.fromtimestamp(t or time.time()).strftime("%H:%M:%S")


def normalize_host(text: str) -> str:
    """Trim the host; expand shorthand numeric IPs (127.0.01 -> 127.0.0.1).

    Returns '!message' for an invalid numeric address.
    """
    host = text.strip()
    if host and all(c.isdigit() or c == "." for c in host):
        parts = host.split(".")
        if len(parts) == 4 and all(p and int(p) <= 255 for p in parts):
            return ".".join(str(int(p)) for p in parts)
        try:
            return socket.inet_ntoa(socket.inet_aton(host))
        except OSError:
            return f"!'{host}' is not a valid IP address."
    return host


def friendly_error(exc: Exception) -> str:
    if isinstance(exc, socket.gaierror):
        return ("Cannot resolve the host name / IP address - check the Host / IP field "
                f"({exc})")
    return str(exc)


# =========================================================================== widgets
class StatusCard(tk.Frame):
    """Small coloured tile: title + value, coloured by state."""

    def __init__(self, master, title: str):
        super().__init__(master, bd=0, padx=12, pady=8)
        self.l_title = tk.Label(self, text=title, font=(FONT, 9), anchor="w")
        self.l_title.pack(fill="x")
        self.l_value = tk.Label(self, text="Not run", font=(FONT, 12, "bold"), anchor="w")
        self.l_value.pack(fill="x")
        self.l_sub = tk.Label(self, text="", font=(FONT, 8), anchor="w")
        self.l_sub.pack(fill="x")
        self.set("neutral", "Not run")

    def set(self, state: str, value: str, sub: str = "") -> None:
        bg, fg = C.STATE.get(state, C.NEUTRAL)
        for w in (self, self.l_title, self.l_value, self.l_sub):
            w.configure(bg=bg)
        self.l_title.configure(fg=fg)
        self.l_value.configure(fg=fg, text=value)
        self.l_sub.configure(fg=fg, text=sub)


class FlowLine(tk.Canvas):
    """Modality -> server diagram that shows the latest DICOM activity."""

    def __init__(self, master, server_kind: str):
        super().__init__(master, height=86, bg=C.CARD, highlightthickness=0, bd=0)
        self.server_kind = server_kind
        self.left = "Modality"
        self.right = server_kind
        self.text = "Waiting for DICOM traffic"
        self.state = "neutral"
        self._anim = None
        self.bind("<Configure>", lambda e: self.redraw())

    def _box(self, x0, x1, title, sub):
        self.create_rectangle(x0, 14, x1, 72, fill="#f7f9fb", outline=C.BORDER)
        self.create_text((x0 + x1) / 2, 34, text=title, font=(FONT, 8), fill=C.MUTED)
        self.create_text((x0 + x1) / 2, 53, text=sub[:18] or "-", font=(FONT, 11, "bold"),
                         fill=C.TEXT)

    def redraw(self) -> None:
        self.delete("all")
        w = max(self.winfo_width(), 400)
        bw = 150
        self._box(6, 6 + bw, "MODALITY (SCU)", self.left)
        self._box(w - 6 - bw, w - 6, f"{self.server_kind.upper()} (SCP)", self.right)
        bg, fg = C.STATE.get(self.state, C.NEUTRAL)
        color = {"neutral": "#c3ccd7"}.get(self.state, fg)
        x0, x1, y = 6 + bw + 8, w - 6 - bw - 8, 43
        self.line = self.create_line(x0, y, x1, y, fill=color, width=2,
                                     dash=(6, 4) if self.state == "neutral" else None,
                                     arrow="last", arrowshape=(10, 12, 4))
        self.x0, self.x1, self.y = x0, x1, y
        tid = self.create_text((x0 + x1) / 2, y - 14, text=self.text, font=(FONT, 9, "bold"),
                               fill=fg)
        bbox = self.bbox(tid)
        if bbox:
            r = self.create_rectangle(bbox[0] - 8, bbox[1] - 3, bbox[2] + 8, bbox[3] + 3,
                                      fill=bg, outline="")
            self.tag_lower(r, tid)

    def set(self, text: str, state: str, left: str | None = None,
            right: str | None = None, pulse: str | None = None) -> None:
        self.text, self.state = text, state
        if left:
            self.left = left
        if right:
            self.right = right
        self.redraw()
        if pulse and self._anim is None:
            self._animate(pulse, 0)

    def _animate(self, direction: str, step: int) -> None:
        self.delete("dot")
        if step > 14:
            self._anim = None
            return
        frac = step / 14
        x = self.x0 + (self.x1 - self.x0) * (frac if direction == "c2s" else 1 - frac)
        self.create_oval(x - 5, self.y - 5, x + 5, self.y + 5, fill=C.ACCENT, outline="",
                         tags="dot")
        self._anim = self.after(28, self._animate, direction, step + 1)


class Table(tk.Frame):
    """Treeview with scrollbars, row colouring, per-row details and DICOM data sets."""

    def __init__(self, master, columns: list[tuple[str, int]], on_select=None,
                 on_open=None, height=10):
        super().__init__(master, bg=C.CARD)
        self.columns = [c for c, _ in columns]
        self.tree = ttk.Treeview(self, columns=self.columns, show="headings",
                                 height=height, selectmode="browse")
        for name, width in columns:
            self.tree.heading(name, text=name, anchor="w")
            self.tree.column(name, width=width, minwidth=40, stretch=True, anchor="w")
        ys = ttk.Scrollbar(self, orient="vertical", command=self.tree.yview)
        xs = ttk.Scrollbar(self, orient="horizontal", command=self.tree.xview)
        self.tree.configure(yscrollcommand=ys.set, xscrollcommand=xs.set)
        self.tree.grid(row=0, column=0, sticky="nsew")
        ys.grid(row=0, column=1, sticky="ns")
        xs.grid(row=1, column=0, sticky="ew")
        self.rowconfigure(0, weight=1)
        self.columnconfigure(0, weight=1)
        for tag, (bg, fg) in (("success", C.SUCCESS), ("failure", C.FAILURE),
                              ("warning", C.WARNING), ("pending", C.INFO)):
            self.tree.tag_configure(tag, background=bg, foreground=fg)
        self.tree.tag_configure("info", background=C.CARD)
        self.details: dict[str, str] = {}
        self.datasets: dict[str, list] = {}
        self._seq = 0
        if on_select:
            self.tree.bind("<<TreeviewSelect>>", lambda e: on_select(self))
        if on_open:
            self.tree.bind("<Double-1>", lambda e: on_open(self))
            self.tree.bind("<Return>", lambda e: on_open(self))

    def selected(self):
        sel = self.tree.selection()
        return sel[0] if sel else None

    def add(self, values, iid=None, tag="info", detail="", datasets=None) -> str:
        if iid is None or self.tree.exists(iid):
            self._seq += 1
            iid = f"{iid or 'row'}#{self._seq}"
        self.tree.insert("", "end", iid=iid, values=values, tags=(tag,))
        if detail:
            self.details[iid] = detail
        if datasets:
            self.datasets[iid] = [d for d in datasets if d[1] is not None]
        self.tree.see(iid)
        return iid

    def add_dataset(self, iid, label: str, ds) -> None:
        if iid and ds is not None:
            self.datasets.setdefault(iid, []).append((label, ds))

    def set(self, iid, column: str, value) -> None:
        if iid and self.tree.exists(iid):
            self.tree.set(iid, column, value)

    def get(self, iid, column: str) -> str:
        if iid and self.tree.exists(iid):
            return self.tree.set(iid, column)
        return ""

    def tag(self, iid, tag: str) -> None:
        if iid and self.tree.exists(iid):
            self.tree.item(iid, tags=(tag,))

    def append_detail(self, iid, text: str) -> None:
        if iid:
            self.details[iid] = self.details.get(iid, "") + text

    def clear(self) -> None:
        self.tree.delete(*self.tree.get_children())
        self.details.clear()
        self.datasets.clear()

    def export_csv(self, title: str) -> None:
        path = filedialog.asksaveasfilename(
            title=f"Export {title}", defaultextension=".csv",
            initialfile=f"{title.replace(' ', '_')}_{dt.datetime.now():%Y%m%d_%H%M%S}.csv",
            filetypes=[("CSV", "*.csv")])
        if not path:
            return
        with open(path, "w", newline="", encoding="utf-8-sig") as f:
            w = csv.writer(f)
            w.writerow(self.columns)
            for iid in self.tree.get_children():
                w.writerow(self.tree.item(iid, "values"))


# =========================================================================== tag viewer
_TEXT_VRS = {"AE", "AS", "CS", "DA", "DS", "DT", "IS", "LO", "LT", "PN", "SH", "ST", "TM",
             "UC", "UI", "UR", "UT"}


def _tag_str(tag) -> str:
    return f"({tag.group:04X},{tag.element:04X})"


def _elem_value(elem) -> str:
    try:
        if elem.VR == "SQ":
            return f"{len(elem.value)} item(s)"
        v = elem.value
        if isinstance(v, (bytes, bytearray)):
            return f"<binary data, {len(v)} bytes>"
        if isinstance(v, MultiValue):
            s = "\\".join(str(x) for x in v)
        else:
            s = str(v)
        if elem.VR == "UI" and s:
            name = uid_name(s)
            if name != s:
                s = f"{s}  [{name}]"
        s = s.replace("\r", " ").replace("\n", " ")
        return s if len(s) <= 400 else s[:400] + " ..."
    except Exception as exc:
        return f"<could not decode: {exc}>"


class TagViewer(tk.Toplevel):
    """Shows every DICOM tag (tag, name, VR, length, value) of the data sets
    attached to a table row; sequences are expandable."""

    def __init__(self, master, title: str, datasets: list, summary: str = ""):
        super().__init__(master)
        self.title(f"DICOM tags - {title}")
        self.geometry("980x640")
        self.minsize(640, 360)
        self.configure(bg=C.BG)
        self.datasets = datasets
        top = tk.Frame(self, bg=C.BG, padx=12, pady=10)
        top.pack(fill="x")
        ttk.Label(top, text=title, style="H1.TLabel").pack(side="left")
        bar = tk.Frame(self, bg=C.BG, padx=12)
        bar.pack(fill="x")
        ttk.Label(bar, text="Search tag / name / value").pack(side="left")
        self.v_search = tk.StringVar()
        e = ttk.Entry(bar, textvariable=self.v_search, width=34)
        e.pack(side="left", padx=6)
        self.v_search.trace_add("write", lambda *a: self.refresh())
        ttk.Button(bar, text="Expand all", command=lambda: self._expand(True)).pack(
            side="left", padx=2)
        ttk.Button(bar, text="Collapse all", command=lambda: self._expand(False)).pack(
            side="left", padx=2)
        ttk.Button(bar, text="Copy value", command=self.copy_value).pack(side="left", padx=2)
        ttk.Button(bar, text="Save as text", command=self.save_text).pack(side="left", padx=2)
        self.l_count = ttk.Label(bar, text="", style="Muted.TLabel")
        self.l_count.pack(side="right")

        body = card(self, padding=0)
        body.pack(fill="both", expand=True, padx=12, pady=10)
        self.nb = ttk.Notebook(body.inner)
        self.nb.pack(fill="both", expand=True)
        self.trees: list[tuple[ttk.Treeview, object]] = []
        for label, ds in datasets:
            f = tk.Frame(self.nb, bg=C.CARD)
            tree = ttk.Treeview(f, columns=("Tag", "VR", "Length", "Value"),
                                show="tree headings", selectmode="browse")
            tree.heading("#0", text="Description", anchor="w")
            tree.column("#0", width=260, stretch=False)
            for col, w in (("Tag", 100), ("VR", 40), ("Length", 60), ("Value", 480)):
                tree.heading(col, text=col, anchor="w")
                tree.column(col, width=w, stretch=(col == "Value"), anchor="w")
            tree.tag_configure("seq", foreground=C.ACCENT)
            tree.tag_configure("item", foreground=C.MUTED)
            tree.tag_configure("hit", background=C.WARNING[0])
            ys = ttk.Scrollbar(f, orient="vertical", command=tree.yview)
            tree.configure(yscrollcommand=ys.set)
            tree.pack(side="left", fill="both", expand=True)
            ys.pack(side="right", fill="y")
            self.nb.add(f, text=f"  {label}  ")
            self.trees.append((tree, ds))
        if summary:
            f = tk.Frame(self.nb, bg=C.CARD)
            t = ScrolledText(f, font=("Consolas", 9), wrap="none", bd=0, padx=8, pady=6)
            t.insert("1.0", summary)
            t.configure(state="disabled")
            t.pack(fill="both", expand=True)
            self.nb.add(f, text="  Summary  ")
        if not datasets and not summary:
            ttk.Label(body.inner, text="No DICOM data set for this row.",
                      style="Card.TLabel").pack(pady=20)
        self.refresh()
        e.focus_set()
        self.bind("<Escape>", lambda ev: self.destroy())

    def _fill(self, tree, parent, ds, needle: str) -> int:
        count = 0
        for elem in ds:
            try:
                desc = elem.name if elem.name and elem.name != "Unknown" else (
                    elem.keyword or "Private / unknown tag")
                value = _elem_value(elem)
                vr = elem.VR or ""
                v = elem.value
                if vr == "SQ" or v is None:
                    length = ""
                elif isinstance(v, (bytes, bytearray)):
                    length = str(len(v))
                elif vr in _TEXT_VRS:
                    length = str(len("\\".join(str(x) for x in v)
                                     if isinstance(v, MultiValue) else str(v)))
                else:
                    length = ""
                tag = _tag_str(elem.tag)
            except Exception as exc:
                desc, value, vr, length, tag = "?", f"<error: {exc}>", "", "", "?"
            hit = bool(needle) and (needle in desc.lower() or needle in tag.lower() or
                                   needle in value.lower() or
                                   needle in (elem.keyword or "").lower())
            if vr == "SQ":
                node = tree.insert(parent, "end", text=desc, values=(tag, vr, "", value),
                                   tags=("seq",) + (("hit",) if hit else ()), open=True)
                sub = 0
                for i, item in enumerate(elem.value or [], 1):
                    inode = tree.insert(node, "end", text=f"Item {i}",
                                        values=("", "", "", ""), tags=("item",), open=True)
                    n = self._fill(tree, inode, item, needle)
                    sub += n
                    if needle and n == 0:
                        tree.delete(inode)
                if needle and not hit and sub == 0:
                    tree.delete(node)
                count += sub + (1 if hit or not needle else 0)
            else:
                if needle and not hit:
                    continue
                tree.insert(parent, "end", text=desc, values=(tag, vr, length, value),
                            tags=("hit",) if hit else ())
                count += 1
        return count

    def refresh(self) -> None:
        needle = self.v_search.get().strip().lower()
        total = 0
        for tree, ds in self.trees:
            tree.delete(*tree.get_children())
            total += self._fill(tree, "", ds, needle)
        self.l_count.configure(text=f"{total} matching element(s)" if needle else
                               f"{total} element(s)")

    def _current(self):
        idx = self.nb.index(self.nb.select()) if self.nb.tabs() else 0
        return self.trees[idx] if idx < len(self.trees) else (None, None)

    def _expand(self, state: bool) -> None:
        tree, _ = self._current()
        if not tree:
            return

        def walk(node):
            for ch in tree.get_children(node):
                tree.item(ch, open=state)
                walk(ch)
        walk("")

    def copy_value(self) -> None:
        tree, _ = self._current()
        if not tree or not tree.selection():
            return
        iid = tree.selection()[0]
        vals = tree.item(iid, "values")
        self.clipboard_clear()
        self.clipboard_append(vals[3] if len(vals) > 3 else tree.item(iid, "text"))

    def save_text(self) -> None:
        path = filedialog.asksaveasfilename(parent=self, defaultextension=".txt",
                                            filetypes=[("Text", "*.txt")])
        if not path:
            return
        with open(path, "w", encoding="utf-8") as f:
            for label, ds in self.datasets:
                f.write(f"===== {label} =====\n{dump(ds)}\n\n")


# =========================================================================== panel
class ServicePanel(tk.Frame):
    KIND = ""
    SERVICE = ""
    TITLE = ""
    DEFAULT_PORT = 104

    def __init__(self, master, app: "App"):
        super().__init__(master, bg=C.BG, padx=18, pady=14)
        self.app = app
        cfg = app.settings.get(self.KIND, {})
        self.v_host = tk.StringVar(value=cfg.get("host", ""))
        self.v_port = tk.StringVar(value=cfg.get("port", str(self.DEFAULT_PORT)))
        self.v_called = tk.StringVar(value=cfg.get("called", ""))
        self.v_calling = tk.StringVar(value=cfg.get("calling", "MODTESTER"))
        self.v_timeout = tk.StringVar(value=cfg.get("timeout", "15"))
        self.v_mode = tk.StringVar(value=cfg.get("mirror_mode", "capture"))
        self.v_listen = tk.StringVar(value=cfg.get("listen", cfg.get("port",
                                                                    str(self.DEFAULT_PORT))))
        iface = cfg.get("iface", ALL_INTERFACES)
        self.v_iface = tk.StringVar(value=iface if interface_exists(iface) else ALL_INTERFACES)
        self.v_capip = tk.StringVar(value=cfg.get("capip", ""))
        # first run (no server configured): show settings; afterwards remember choice
        self.settings_open = cfg.get("settings_open", not cfg.get("host"))
        self.monitor = None
        self.assoc_rows: dict[str, str] = {}
        self.counters: dict[str, int] = {}
        self.tables: list[tuple[str, Table]] = []
        self._build()

    # ---------------------------------------------------------------- settings
    def get_settings(self) -> dict:
        return {"host": self.v_host.get(), "port": self.v_port.get(),
                "called": self.v_called.get(), "calling": self.v_calling.get(),
                "timeout": self.v_timeout.get(), "mirror_mode": self.v_mode.get(),
                "listen": self.v_listen.get(), "capip": self.v_capip.get(),
                "iface": self.v_iface.get(), "settings_open": self.settings_open}

    # ---------------------------------------------------------------- layout
    def _build(self) -> None:
        # header ---------------------------------------------------------
        head = tk.Frame(self, bg=C.BG)
        head.pack(fill="x")
        left = tk.Frame(head, bg=C.BG)
        left.pack(side="left")
        ttk.Label(left, text=self.TITLE, style="H1.TLabel").pack(anchor="w")
        self.l_target = ttk.Label(left, text="", style="Sub.TLabel")
        self.l_target.pack(anchor="w")
        for v in (self.v_host, self.v_port, self.v_called):
            v.trace_add("write", lambda *a: self._update_target())
        right = tk.Frame(head, bg=C.BG)
        right.pack(side="right")
        self.b_settings = ttk.Button(right, command=self.toggle_settings)
        self.b_settings.pack(side="left", padx=3)
        ttk.Button(right, text="Run all tests", command=self.do_all).pack(side="left", padx=3)
        self.b_start = ttk.Button(right, text=f"{ICONS['play']}  Start mirror",
                                  style="Accent.TButton", command=self.toggle_monitor)
        self.b_start.pack(side="left", padx=3)

        # settings card ------------------------------------------------------
        self.settings_card = card(self, padding=14)
        sc = self.settings_card.inner
        sc.columnconfigure(0, weight=1)
        sc.columnconfigure(1, weight=1)
        tgt = tk.Frame(sc, bg=C.CARD)
        tgt.grid(row=0, column=0, sticky="nw", padx=(0, 20))
        ttk.Label(tgt, text=f"{self.SERVICE} server", style="H2.TLabel").grid(
            row=0, column=0, columnspan=4, sticky="w", pady=(0, 6))
        fields = (("Host / IP", self.v_host, 18), ("DICOM port", self.v_port, 7),
                  (f"{self.SERVICE} AE title (called)", self.v_called, 16),
                  ("Modality AE title (calling)", self.v_calling, 16),
                  ("Timeout (s)", self.v_timeout, 5))
        for i, (label, var, w) in enumerate(fields):
            r, c = 1 + i // 2, (i % 2) * 2
            ttk.Label(tgt, text=label, style="CardMuted.TLabel").grid(
                row=r, column=c, sticky="e", padx=(0, 6), pady=3)
            ttk.Entry(tgt, textvariable=var, width=w).grid(row=r, column=c + 1, sticky="w",
                                                          padx=(0, 14), pady=3)
        btns = tk.Frame(tgt, bg=C.CARD)
        btns.grid(row=5, column=0, columnspan=4, sticky="w", pady=(8, 0))
        ttk.Button(btns, text="Ping", command=self.do_ping).pack(side="left", padx=(0, 4))
        ttk.Button(btns, text="Port check", command=self.do_port).pack(side="left", padx=4)
        ttk.Button(btns, text="C-ECHO", command=self.do_echo).pack(side="left", padx=4)
        self._extra_buttons(btns)
        self._extra_target(tgt)

        mon = tk.Frame(sc, bg=C.CARD)
        mon.grid(row=0, column=1, sticky="nw")
        ttk.Label(mon, text="Port mirror", style="H2.TLabel").grid(
            row=0, column=0, columnspan=4, sticky="w", pady=(0, 6))
        ttk.Radiobutton(mon, text="Passive capture - built into Windows, nothing to install",
                        variable=self.v_mode, value="capture", style="Card.TRadiobutton",
                        command=self._mode_changed).grid(row=1, column=0, columnspan=4,
                                                         sticky="w")
        ttk.Label(mon, text="Interface", style="CardMuted.TLabel").grid(
            row=2, column=0, sticky="e", padx=(18, 6), pady=3)
        self.cb_iface = ttk.Combobox(mon, textvariable=self.v_iface, width=34)
        self.cb_iface.grid(row=2, column=1, columnspan=2, sticky="w", pady=3)
        self.b_refresh = ttk.Button(mon, text="Refresh", command=self._load_ifaces)
        self.b_refresh.grid(row=2, column=3, sticky="w", padx=4)
        ttk.Label(mon, text="Server IP filter", style="CardMuted.TLabel").grid(
            row=3, column=0, sticky="e", padx=(18, 6), pady=3)
        self.e_capip = ttk.Entry(mon, textvariable=self.v_capip, width=18)
        self.e_capip.grid(row=3, column=1, sticky="w", pady=3)
        ttk.Label(mon, text="blank = any IP", style="CardMuted.TLabel").grid(
            row=3, column=2, columnspan=2, sticky="w", padx=6)
        ttk.Radiobutton(mon, text="Relay mirror - point the modality to this PC",
                        variable=self.v_mode, value="relay", style="Card.TRadiobutton",
                        command=self._mode_changed).grid(row=4, column=0, columnspan=4,
                                                         sticky="w", pady=(6, 0))
        ttk.Label(mon, text="Listen port", style="CardMuted.TLabel").grid(
            row=5, column=0, sticky="e", padx=(18, 6), pady=3)
        self.e_listen = ttk.Entry(mon, textvariable=self.v_listen, width=7)
        self.e_listen.grid(row=5, column=1, sticky="w", pady=3)
        self.l_myip = ttk.Label(mon, text="", style="CardMuted.TLabel")
        self.l_myip.grid(row=6, column=0, columnspan=4, sticky="w", padx=(18, 0))

        # status cards -------------------------------------------------------
        self.cards_row = tk.Frame(self, bg=C.BG)
        self.card_ping = StatusCard(self.cards_row, "Ping")
        self.card_port = StatusCard(self.cards_row, "DICOM port")
        self.card_echo = StatusCard(self.cards_row, "C-ECHO")
        self.card_mirror = StatusCard(self.cards_row, "Port mirror")
        self.card_mirror.set("neutral", "Stopped")
        for i, cw in enumerate((self.card_ping, self.card_port, self.card_echo,
                                self.card_mirror)):
            cw.grid(row=0, column=i, sticky="nsew", padx=(0 if i == 0 else 8, 0))
            self.cards_row.columnconfigure(i, weight=1, uniform="cards")

        # flow line ----------------------------------------------------------
        fl = card(self, padding=6)
        self.flow_card = fl
        self.flow = FlowLine(fl.inner, self.SERVICE)
        self.flow.pack(fill="x")

        # results ------------------------------------------------------------
        self.results = card(self, padding=0)
        rc = self.results.inner
        top = tk.Frame(rc, bg=C.CARD, padx=12, pady=8)
        top.pack(fill="x")
        self.l_counts = tk.Label(top, text="", bg=C.CARD, fg=C.MUTED, font=(FONT, 9),
                                 anchor="w")
        self.l_counts.pack(side="left")
        ttk.Button(top, text="Clear", style="Link.TButton", command=self.clear).pack(
            side="right")
        ttk.Button(top, text="Export CSV", style="Link.TButton",
                   command=self._export_current).pack(side="right")
        sel = tk.Frame(rc, bg="#f7f9fb", padx=12, pady=6)
        sel.pack(side="bottom", fill="x")  # packed before the notebook: never squeezed out
        self.nb = ttk.Notebook(rc)
        self.nb.pack(fill="both", expand=True)
        self._build_results()
        self.assoc = self._table("Associations", [
            ("Time", 70), ("Client (modality)", 140), ("Calling AE", 100),
            ("Called AE", 100), ("Result", 230), ("Closed", 170)])
        self.nb.bind("<<NotebookTabChanged>>", lambda e: self._on_select(None))
        self.l_sel = tk.Label(sel, text="Select a row to see its DICOM tags", bg="#f7f9fb",
                              fg=C.MUTED, font=(FONT, 9), anchor="w")
        self.l_sel.pack(side="left", fill="x", expand=True)
        self.b_details = ttk.Button(sel, text="More details  (DICOM tags)",
                                    command=lambda: self.open_details(None))
        self.b_details.pack(side="right")

        self._layout()
        self._mode_changed()
        self._update_counts()
        self._update_target()
        self.l_myip.configure(text="This PC: " + ", ".join(local_ips()))

    def _layout(self) -> None:
        for w in (self.settings_card, self.cards_row, self.flow_card, self.results):
            w.pack_forget()
        if self.settings_open:
            self.settings_card.pack(fill="x", pady=(12, 0))
        self.cards_row.pack(fill="x", pady=(12, 0))
        self.flow_card.pack(fill="x", pady=(12, 0))
        self.results.pack(fill="both", expand=True, pady=(12, 0))
        self.b_settings.configure(
            text=f"{ICONS['settings']}  Settings {ICONS['up'] if self.settings_open else ICONS['down']}")

    def toggle_settings(self) -> None:
        self.settings_open = not self.settings_open
        self._layout()

    def _update_target(self) -> None:
        h = self.v_host.get().strip() or "(host not set)"
        ae = self.v_called.get().strip() or "(AE not set)"
        self.l_target.configure(text=f"{ae}  @  {h} : {self.v_port.get().strip()}")
        self.flow.right = self.v_called.get().strip() or self.SERVICE
        self.flow.redraw()

    def _table(self, title: str, columns, height=4) -> Table:
        t = Table(self.nb, columns, on_select=self._on_select, on_open=self.open_details,
                  height=height)
        self.nb.add(t, text=f"  {title}  ")
        self.tables.append((title, t))
        return t

    def _current_table(self) -> Table | None:
        try:
            w = self.nametowidget(self.nb.select())
        except Exception:
            return None
        return w if isinstance(w, Table) else None

    def _on_select(self, table: Table | None) -> None:
        table = table or self._current_table()
        iid = table.selected() if table else None
        if not iid:
            self.l_sel.configure(text="Select a row, then click More details (or double-click "
                                      "the row) to see all DICOM tags")
            return
        vals = table.tree.item(iid, "values")
        n = sum(len(ds) for _, ds in table.datasets.get(iid, []))
        what = "  |  ".join(str(v) for v in vals[1:5] if str(v))
        self.l_sel.configure(text=f"Selected: {what}" +
                                  (f"   ({n} DICOM elements)" if n else ""))

    def open_details(self, table: Table | None) -> None:
        table = table or self._current_table()
        iid = table.selected() if table else None
        if not iid:
            messagebox.showinfo(APP_NAME, "Select a row first.")
            return
        vals = table.tree.item(iid, "values")
        title = " - ".join(str(v) for v in vals[1:4] if str(v)) or "row"
        TagViewer(self, title, table.datasets.get(iid, []), table.details.get(iid, ""))

    def _extra_buttons(self, frame) -> None:
        pass

    def _extra_target(self, frame) -> None:
        pass

    def _build_results(self) -> None:
        raise NotImplementedError

    def _export_current(self) -> None:
        t = self._current_table()
        if t:
            t.export_csv(f"{self.KIND}_{self.nb.tab(self.nb.select(), 'text').strip()}")

    def clear(self) -> None:
        for _, t in self.tables:
            t.clear()
        self.assoc_rows.clear()
        self.counters = {k: 0 for k in self.counters}
        self._update_counts()
        self._on_select(None)

    def _mode_changed(self) -> None:
        relay = self.v_mode.get() == "relay"
        self.e_listen.config(state="normal" if relay else "disabled")
        self.cb_iface.config(state="disabled" if relay else "normal")
        self.e_capip.config(state="disabled" if relay else "normal")
        self.b_refresh.config(state="disabled" if relay else "normal")
        if not relay and not self.cb_iface.cget("values"):
            self._load_ifaces()

    def _load_ifaces(self) -> None:
        self.cb_iface.config(values=capture_interfaces())
        if not self.v_iface.get():
            self.v_iface.set(ALL_INTERFACES)

    # ---------------------------------------------------------------- params
    def _target(self):
        host = normalize_host(self.v_host.get())
        if not host:
            messagebox.showwarning(APP_NAME, f"Enter the {self.SERVICE} host / IP first.")
            if not self.settings_open:
                self.toggle_settings()
            return None
        if host != self.v_host.get():
            if host.startswith("!"):
                messagebox.showwarning(APP_NAME, host[1:])
                return None
            self.app.log(f"[{self.SERVICE}] Host '{self.v_host.get().strip()}' is not a "
                         f"complete IP address - corrected to {host}", "warning")
            self.v_host.set(host)
        try:
            port = int(self.v_port.get())
            timeout = float(self.v_timeout.get() or 15)
        except ValueError:
            messagebox.showwarning(APP_NAME, "Port and timeout must be numbers.")
            return None
        return host, port, self.v_called.get().strip(), self.v_calling.get().strip(), timeout

    def _report(self, card: StatusCard | None = None, ok_text="OK", fail_text="Failed"):
        def cb(res):
            ok, text = res[0], res[1]
            first, _, rest = text.partition("\n")
            self.app.log(f"[{self.SERVICE}] {first}", "ok" if ok else "error")
            if rest.strip():
                self.app.log(rest.rstrip(), "detail")
            if card is not None:
                card.set("success" if ok else "failure", ok_text if ok else fail_text,
                         ts_now())
        return cb

    # ---------------------------------------------------------------- actions
    def do_ping(self):
        t = self._target()
        if t:
            from .net_tools import ping
            self.card_ping.set("running", "Running...")
            self.app.log(f"[{self.SERVICE}] Pinging {t[0]} ...")
            self.app.run_bg(lambda: ping(t[0]), self._report(self.card_ping, "Reachable",
                                                             "No reply"))

    def do_port(self):
        t = self._target()
        if t:
            from .net_tools import tcp_check
            self.card_port.set("running", "Running...")
            self.app.run_bg(lambda: tcp_check(t[0], t[1], min(t[4], 10)),
                            self._report(self.card_port, f"Port {t[1]} open",
                                         f"Port {t[1]} closed"))

    def do_echo(self):
        t = self._target()
        if t:
            from .net_tools import c_echo
            self.card_echo.set("running", "Running...")
            self.app.log(f"[{self.SERVICE}] C-ECHO {t[3]} -> {t[2]}@{t[0]}:{t[1]} ...")
            self.app.run_bg(lambda: c_echo(*t[:4], timeout=t[4]),
                            self._report(self.card_echo, "Success", "Failed"))

    def do_all(self):
        t = self._target()
        if not t:
            return
        from .net_tools import c_echo, ping, tcp_check
        for cw in (self.card_ping, self.card_port, self.card_echo):
            cw.set("running", "Running...")
        self.app.log(f"[{self.SERVICE}] Running Ping + Port check + C-ECHO against "
                     f"{t[2]}@{t[0]}:{t[1]} ...")

        def work():
            res = [ping(t[0], count=2), tcp_check(t[0], t[1], min(t[4], 10))]
            res.append(c_echo(*t[:4], timeout=t[4]) if res[1][0] else
                       (False, "C-ECHO skipped (port not reachable)"))
            return res

        def done(results):
            self._report(self.card_ping, "Reachable", "No reply")(results[0])
            self._report(self.card_port, f"Port {t[1]} open", f"Port {t[1]} closed")(
                results[1])
            self._report(self.card_echo, "Success", "Failed")(results[2])
            verdict = all(r[0] for r in results)
            self.app.log(f"[{self.SERVICE}] Overall: {'PASS' if verdict else 'FAIL'}",
                         "ok" if verdict else "error")
        self.app.run_bg(work, done)

    # ---------------------------------------------------------------- monitor
    def toggle_monitor(self):
        if self.monitor:
            mon, self.monitor = self.monitor, None
            threading.Thread(target=mon.stop, daemon=True).start()
            self.b_start.configure(text=f"{ICONS['play']}  Start mirror",
                                   style="Accent.TButton")
            self.card_mirror.set("neutral", "Stopped", ts_now())
            self.flow.set("Mirror stopped", "neutral")
            return
        emit = lambda ev: self.app.q.put(("event", self, ev))  # noqa: E731
        try:
            if self.v_mode.get() == "relay":
                t = self._target()
                if not t:
                    return
                listen = int(self.v_listen.get() or t[1])
                if t[0] in local_ips() + ["127.0.0.1", "localhost"] and listen == t[1]:
                    raise ValueError("Target server is this PC and listen port equals the "
                                     "server port - choose another listen port or use "
                                     "Passive capture.")
                mon = RelayMonitor("0.0.0.0", listen, t[0], t[1], emit,
                                   connect_timeout=t[4])
            else:
                port = int(self.v_port.get())
                capip = normalize_host(self.v_capip.get())
                if capip.startswith("!"):
                    raise ValueError("Server IP filter: " + capip[1:])
                if not interface_exists(self.v_iface.get()):
                    self.app.log(f"[{self.SERVICE}] Interface '{self.v_iface.get()}' no longer "
                                 f"exists on this PC - using All interfaces", "warning")
                    self.v_iface.set(ALL_INTERFACES)
                extra = []
                host_ip = capture_ip_for_host(normalize_host(self.v_host.get()).lstrip("!"))
                if host_ip:
                    extra.append(host_ip)  # e.g. PACS on 127.0.0.1 -> loopback
                mon = RawCaptureMonitor(self.v_iface.get(), port, capip, emit, extra_ips=extra)
            mon.start()
        except Exception as exc:
            self.app.log(f"[{self.SERVICE}] Mirror start failed: {exc}", "error")
            self.card_mirror.set("failure", "Not started", "see log")
            messagebox.showerror(APP_NAME, str(exc))
            return
        self.monitor = mon
        self.b_start.configure(text=f"{ICONS['stop']}  Stop mirror", style="Danger.TButton")
        if self.v_mode.get() == "relay":
            self.card_mirror.set("info", "Relaying", f"listen port {self.v_listen.get()}")
            self.app.log(f"[{self.SERVICE}] Configure the modality's {self.SERVICE} node as: "
                         f"IP {', '.join(local_ips())}  port {self.v_listen.get()}  AE title "
                         f"{self.v_called.get() or '(unchanged)'}", "ok")
        else:
            self.card_mirror.set("info", "Capturing", f"port {self.v_port.get()}")
            self.app.log(f"[{self.SERVICE}] Watching DICOM port {self.v_port.get()} on this PC - "
                         f"now send images / worklist queries from the modality", "ok")
        self.flow.set(f"Listening on port {self.v_port.get() if self.v_mode.get() == 'capture' else self.v_listen.get()}",
                      "info")

    # ---------------------------------------------------------------- events
    def _count(self, key: str, n: int = 1):
        self.counters[key] = self.counters.get(key, 0) + n

    def _update_counts(self):
        self.l_counts.configure(text="     ".join(f"{k}  {v}" for k, v in self.counters.items()))

    def handle_event(self, ev: dict) -> None:
        et = ev["type"]
        conn = ev.get("conn", "")
        row = self.assoc_rows.get(conn)
        S = self.SERVICE
        if et == "monitor":
            self.app.log(f"[{S}] {ev['text']}", ev.get("level", "info"))
        elif et == "warning":
            self.app.log(f"[{S}] {conn}: {ev['text']}", "warning")
        elif et == "conn_open":
            self.assoc_rows[conn] = self.assoc.add(
                (ts_now(ev["time"]), ev["client"], "", "", "TCP connected" +
                 (" (mid-stream)" if ev.get("midstream") else ""), ""),
                iid=f"as-{conn}", tag="pending",
                detail=f"Connection {conn}\nClient : {ev['client']}\nServer : {ev['server']}\n")
            self.app.log(f"[{S}] TCP connection {ev['client']} -> {ev['server']}")
            self.flow.set(f"TCP connect from {ev['client'].split(':')[0]}", "info",
                          pulse="c2s")
        elif et == "conn_error":
            if row:
                self.assoc.set(row, "Result", "Relay could not reach server")
                self.assoc.tag(row, "failure")
            self.app.log(f"[{S}] {ev['text']}", "error")
            self.flow.set("Server not reachable", "failure")
        elif et == "assoc_rq":
            self._count("Associations")
            if row:
                self.assoc.set(row, "Calling AE", ev["calling"])
                self.assoc.set(row, "Called AE", ev["called"])
                self.assoc.set(row, "Result", "Requested...")
                lines = [f"\nA-ASSOCIATE-RQ  {ev['calling']} -> {ev['called']}",
                         f"Implementation: {ev.get('implementation', '')}",
                         f"Max PDU: {ev.get('max_pdu')}", "Proposed presentation contexts:"]
                for cid, c in sorted(ev["contexts"].items()):
                    lines.append(f"  [{cid}] {uid_name(c['abstract'])}")
                    for ts in c["proposed"]:
                        lines.append(f"        TS {uid_name(ts)}")
                self.assoc.append_detail(row, "\n".join(lines) + "\n")
            self.app.log(f"[{S}] A-ASSOCIATE-RQ {ev['calling']} -> {ev['called']} "
                         f"from {ev['client']} ({len(ev['contexts'])} contexts)")
            self.flow.set("Association requested", "info", left=ev["calling"],
                          right=ev["called"], pulse="c2s")
        elif et == "assoc_ac":
            if row:
                self.assoc.set(row, "Result", f"Accepted ({ev['accepted']}/"
                                              f"{len(ev['contexts'])} contexts)")
                self.assoc.tag(row, "success" if ev["accepted"] else "warning")
                lines = ["\nA-ASSOCIATE-AC  presentation context results:"]
                for cid, c in sorted(ev["contexts"].items()):
                    lines.append(f"  [{cid}] {uid_name(c['abstract'])}: {c['result']}"
                                 + (f"  TS={uid_name(c['ts'])}" if c["ts"] else ""))
                self.assoc.append_detail(row, "\n".join(lines) + "\n")
            self.app.log(f"[{S}] A-ASSOCIATE-AC {ev['called']} accepted {ev['calling']} "
                         f"({ev['accepted']} contexts accepted)", "ok")
            if not ev["accepted"]:
                self.app.log(f"[{S}] WARNING: association accepted but no presentation "
                             f"context accepted - SOP class / transfer syntax mismatch",
                             "warning")
            self.flow.set("Association accepted" if ev["accepted"] else
                          "Accepted - no context accepted",
                          "success" if ev["accepted"] else "warning", pulse="s2c")
        elif et == "assoc_rj":
            self._count("Rejected")
            txt = f"REJECTED: {ev['reason']} ({ev['result']}, {ev['source']})"
            if row:
                self.assoc.set(row, "Result", txt)
                self.assoc.tag(row, "failure")
            self.app.log(f"[{S}] A-ASSOCIATE-RJ {ev['called']} rejected {ev['calling']}: "
                         f"{ev['reason']} - check AE title configuration", "error")
            self.flow.set(f"Rejected: {ev['reason']}", "failure", pulse="s2c")
        elif et in ("release_rq", "release_rp"):
            if et == "release_rp" and row:
                self.assoc.append_detail(row, "\nAssociation released normally\n")
        elif et == "abort":
            if row:
                self.assoc.set(row, "Result", f"ABORTED by {ev['source']} ({ev['reason']})")
                self.assoc.tag(row, "failure")
            self.app.log(f"[{S}] A-ABORT from {ev['source']}: {ev['reason']}", "error")
            self.flow.set(f"Aborted by {ev['source']}", "failure")
        elif et == "conn_close":
            if row:
                self.assoc.set(row, "Closed", f"{ts_now(ev['time'])}  "
                               f"{fmt_size(ev['bytes_c2s'])} up / "
                               f"{fmt_size(ev['bytes_s2c'])} down")
                if self.assoc.get(row, "Result") in ("TCP connected", "Requested..."):
                    self.assoc.set(row, "Result", "Closed without DICOM association")
                    self.assoc.tag(row, "warning")
        elif et == "dimse":
            cmd = ev["command"]
            if cmd.startswith("C-ECHO"):
                if cmd.endswith("RQ"):
                    self.app.log(f"[{S}] C-ECHO request {ev['calling']} -> {ev['called']}")
                    self.flow.set("C-ECHO request", "info", pulse="c2s")
                else:
                    cat = status_category(ev["status"])
                    self.app.log(f"[{S}] C-ECHO response: {status_text(ev['status'])}",
                                 "ok" if cat == "success" else "error")
                    self._count("Echoes")
                    self.flow.set(f"C-ECHO {status_text(ev['status'])}",
                                  "success" if cat == "success" else "failure", pulse="s2c")
            else:
                self.handle_dimse(ev)
        self._update_counts()

    def handle_dimse(self, ev: dict) -> None:
        self.app.log(f"[{self.SERVICE}] {ev['command']} {ev['calling']} -> {ev['called']} "
                     f"{status_text(ev['status'])}")


# =========================================================================== PACS
class PacsPanel(ServicePanel):
    KIND = "pacs"
    SERVICE = "PACS"
    TITLE = "PACS image transfer"
    DEFAULT_PORT = 104

    def _extra_buttons(self, frame):
        ttk.Button(frame, text="Send test image", command=self.do_store).pack(
            side="left", padx=4)

    def _build_results(self):
        self.counters = {"Associations": 0, "Images sent": 0, "Stored OK": 0,
                         "Warnings": 0, "Failed": 0, "Rejected": 0, "Echoes": 0}
        self.images = self._table("Images received by PACS", [
            ("Time", 70), ("Calling AE", 95), ("Called AE", 95), ("Patient Name", 150),
            ("Patient ID", 95), ("Accession", 95), ("Modality", 60), ("Study Date", 80),
            ("Study Description", 160), ("Series", 50), ("Image", 50),
            ("SOP Class", 170), ("Size", 70), ("Duration", 65), ("Status", 200)], height=12)
        self.img_rows: dict[tuple, str] = {}

    def clear(self):
        self.img_rows.clear()
        super().clear()

    def do_store(self):
        t = self._target()
        if not t:
            return
        if not messagebox.askyesno(
                APP_NAME, "This sends a small 64x64 Secondary Capture test image to the "
                          f"PACS ({t[2]}@{t[0]}:{t[1]}) with patient TEST^CONNECTIVITY.\n\n"
                          "It will be stored on the PACS. Continue?"):
            return
        from .net_tools import send_test_image
        self.app.log(f"[PACS] Sending test image {t[3]} -> {t[2]}@{t[0]}:{t[1]} ...")
        self.app.run_bg(lambda: send_test_image(*t[:4], timeout=t[4]), self._report())

    def handle_dimse(self, ev):
        cmd = ev["command"]
        key = (ev["conn"], ev["msg_id"] if cmd.endswith("RQ") else ev["msg_id_rsp"])
        if cmd == "C-STORE-RQ":
            ds = ev["ds"]
            self._count("Images sent")
            detail = (f"C-STORE-RQ  {ev['calling']} -> {ev['called']}\n"
                      f"Client: {ev['client']}   Server: {ev['server']}\n"
                      f"SOP Class: {uid_name(ev['sop_class'])}\n"
                      f"SOP Instance: {ev['sop_instance']}\n"
                      f"Transfer syntax: {uid_name(ev['transfer_syntax'] or '')}\n"
                      f"Data set size: {fmt_size(ev['ds_size'])} (pixel data not kept)\n")
            self.img_rows[key] = self.images.add((
                ts_now(ev["time"]), ev["calling"], ev["called"], sval(ds, "PatientName"),
                sval(ds, "PatientID"), sval(ds, "AccessionNumber"), sval(ds, "Modality"),
                fmt_date(sval(ds, "StudyDate")), sval(ds, "StudyDescription"),
                sval(ds, "SeriesNumber"), sval(ds, "InstanceNumber"),
                uid_name(ev["sop_class"]), fmt_size(ev["ds_size"]),
                f"{ev['duration']:.2f}s", "Sent - waiting for PACS response"),
                iid=f"img-{ev['conn']}-{ev['msg_id']}", tag="pending", detail=detail,
                datasets=[("Image header", ds), ("C-STORE-RQ command", ev["cmd_ds"])])
            self.flow.set(f"C-STORE  {sval(ds, 'PatientName') or 'image'}", "info",
                          pulse="c2s")
        elif cmd == "C-STORE-RSP":
            row = self.img_rows.pop(key, None)
            cat = status_category(ev["status"])
            txt = status_text(ev["status"])
            if cat == "success":
                self._count("Stored OK")
            elif cat == "warning":
                self._count("Warnings")
            else:
                self._count("Failed")
                self.app.log(f"[PACS] C-STORE FAILED {ev['calling']} -> {ev['called']}: "
                             f"{txt}  SOP {ev['sop_instance']}", "error")
            if row:
                self.images.set(row, "Status", f"PACS: {txt}")
                self.images.tag(row, cat)
                self.images.append_detail(row, f"\nC-STORE-RSP: {txt}\n")
                self.images.add_dataset(row, "C-STORE-RSP command", ev["cmd_ds"])
            self.flow.set(f"Stored: {txt}  ({self.counters.get('Stored OK', 0)} images)",
                          "success" if cat == "success" else
                          ("warning" if cat == "warning" else "failure"), pulse="s2c")
        else:
            super().handle_dimse(ev)


# =========================================================================== Worklist
class WorklistPanel(ServicePanel):
    KIND = "mwl"
    SERVICE = "Worklist"
    TITLE = "Modality worklist"
    DEFAULT_PORT = 104

    def _extra_target(self, frame):
        cfg = self.app.settings.get(self.KIND, {})
        self.v_q_mod = tk.StringVar(value=cfg.get("q_mod", ""))
        self.v_q_station = tk.StringVar(value=cfg.get("q_station", ""))
        self.v_q_date = tk.StringVar(value=cfg.get("q_date", "TODAY"))
        self.v_q_name = tk.StringVar(value="")
        ttk.Label(frame, text="Query filters (blank = any)", style="H2.TLabel").grid(
            row=6, column=0, columnspan=4, sticky="w", pady=(12, 4))
        for i, (label, var, w) in enumerate((
                ("Modality", self.v_q_mod, 8), ("Station AE", self.v_q_station, 16),
                ("Date (YYYYMMDD / TODAY / a-b)", self.v_q_date, 18),
                ("Patient name", self.v_q_name, 16))):
            r, c = 7 + i // 2, (i % 2) * 2
            ttk.Label(frame, text=label, style="CardMuted.TLabel").grid(
                row=r, column=c, sticky="e", padx=(0, 6), pady=3)
            ttk.Entry(frame, textvariable=var, width=w).grid(row=r, column=c + 1, sticky="w",
                                                            padx=(0, 14), pady=3)

    def get_settings(self):
        d = super().get_settings()
        d.update(q_mod=self.v_q_mod.get(), q_station=self.v_q_station.get(),
                 q_date=self.v_q_date.get())
        return d

    def _extra_buttons(self, frame):
        ttk.Button(frame, text="Query worklist", command=self.do_query).pack(
            side="left", padx=4)

    def _build_results(self):
        self.counters = {"Associations": 0, "Queries": 0, "Worklist items returned": 0,
                         "Failed": 0, "Rejected": 0, "Echoes": 0}
        self.queries = self._table("Queries received", [
            ("Time", 70), ("Client (modality)", 130), ("Calling AE", 100),
            ("Called AE", 100), ("Query keys", 380), ("Items", 50), ("Duration", 65),
            ("Status", 180)])
        self.items = self._table("Worklist sent to modality", [
            ("Time", 70), ("Source", 150), ("Patient Name", 150), ("Patient ID", 95),
            ("Birth Date", 80), ("Sex", 35), ("Accession", 95), ("Requested Proc ID", 95),
            ("Procedure Description", 170), ("Modality", 60), ("Station AE", 90),
            ("Sched. Date", 80), ("Sched. Time", 65), ("Referring Physician", 130),
            ("Study Instance UID", 220)], height=12)
        self.q_rows: dict[tuple, str] = {}
        self._q_start: dict[tuple, float] = {}

    def clear(self):
        self.q_rows.clear()
        super().clear()

    def _date_filter(self) -> str:
        v = self.v_q_date.get().strip().upper()
        if v == "TODAY":
            return dt.date.today().strftime("%Y%m%d")
        return v.replace(" ", "")

    def _add_item(self, ds, source: str, t: float) -> None:
        sps = sps_item(ds)
        self.items.add((
            ts_now(t), source, sval(ds, "PatientName"), sval(ds, "PatientID"),
            fmt_date(sval(ds, "PatientBirthDate")), sval(ds, "PatientSex"),
            sval(ds, "AccessionNumber"), sval(ds, "RequestedProcedureID"),
            sval(ds, "RequestedProcedureDescription") or
            sval(sps, "ScheduledProcedureStepDescription"),
            sval(sps, "Modality"), sval(sps, "ScheduledStationAETitle"),
            fmt_date(sval(sps, "ScheduledProcedureStepStartDate")),
            fmt_time(sval(sps, "ScheduledProcedureStepStartTime")),
            sval(ds, "ReferringPhysicianName"), sval(ds, "StudyInstanceUID")),
            iid="item", tag="success", detail=f"Worklist item ({source})\n",
            datasets=[("Worklist item", ds)])

    def do_query(self):
        t = self._target()
        if not t:
            return
        from .net_tools import build_mwl_query, mwl_query
        q = build_mwl_query(modality=self.v_q_mod.get().strip(),
                            station_ae=self.v_q_station.get().strip(),
                            date=self._date_filter(),
                            patient_name=self.v_q_name.get().strip())
        self.app.log(f"[Worklist] C-FIND {t[3]} -> {t[2]}@{t[0]}:{t[1]}  keys: "
                     f"{matching_keys(q)}")

        def done(res):
            ok, text, items = res
            self.app.log(f"[Worklist] {text}", "ok" if ok else "error")
            now = time.time()
            for ds in items:
                self._add_item(ds, f"Active query ({t[3]})", now)
            if items:
                self.nb.select(self.items)
        self.app.run_bg(lambda: mwl_query(*t[:4], q, timeout=t[4]), done)

    def handle_dimse(self, ev):
        cmd = ev["command"]
        key = (ev["conn"], ev["msg_id"] if cmd.endswith("RQ") else ev["msg_id_rsp"])
        if cmd == "C-FIND-RQ":
            self._count("Queries")
            ds = ev["ds"]
            keys = matching_keys(ds) if ds is not None else ""
            self.q_rows[key] = self.queries.add((
                ts_now(ev["time"]), ev["client"], ev["calling"], ev["called"], keys, 0, "",
                "Querying..."), iid=f"q-{ev['conn']}-{ev['msg_id']}", tag="pending",
                detail=(f"C-FIND-RQ  {ev['calling']} -> {ev['called']}\n"
                        f"SOP Class: {uid_name(ev['sop_class'])}\n"),
                datasets=[("Query identifier", ds), ("C-FIND-RQ command", ev["cmd_ds"])])
            self._q_start[key] = ev["time"]
            self.app.log(f"[Worklist] C-FIND query from {ev['calling']} ({ev['client']}): "
                         f"{keys}")
            self.flow.set("Worklist query (C-FIND)", "info", pulse="c2s")
        elif cmd == "C-FIND-RSP":
            row = self.q_rows.get(key)
            cat = status_category(ev["status"])
            if cat == "pending":
                if ev["ds"] is not None:
                    self._count("Worklist items returned")
                    self._add_item(ev["ds"], f"Mirror -> {ev['calling']}", ev["time"])
                    if row:
                        try:
                            n = int(self.queries.get(row, "Items") or 0) + 1
                        except ValueError:
                            n = 1
                        self.queries.set(row, "Items", n)
                    self.flow.set(f"Worklist item: {sval(ev['ds'], 'PatientName')}", "info",
                                  pulse="s2c")
            else:
                self.q_rows.pop(key, None)
                start = self._q_start.pop(key, ev["time"])
                txt = status_text(ev["status"])
                if cat not in ("success", "warning"):
                    self._count("Failed")
                n = self.queries.get(row, "Items") if row else "?"
                if row:
                    self.queries.set(row, "Status", txt)
                    self.queries.set(row, "Duration", f"{ev['time'] - start:.2f}s")
                    self.queries.tag(row, cat if cat != "success" or n not in ("0", 0)
                                     else "warning")
                    self.queries.append_detail(row, f"\nFinal C-FIND-RSP: {txt}, "
                                                    f"{n} item(s) returned\n")
                self.app.log(f"[Worklist] Query from {ev['calling']} finished: {txt}, "
                             f"{n} item(s) sent to modality",
                             "ok" if cat == "success" else "error")
                self.flow.set(f"Query {txt}: {n} item(s) sent", "success" if cat == "success"
                              else "failure", pulse="s2c")
        else:
            super().handle_dimse(ev)


# =========================================================================== help
HELP_TEXT = f"""{APP_NAME} v{__version__}
{CREDIT}  |  {BUILT_WITH}

PURPOSE
  Verify modality connectivity to the PACS (image storage) and to the Modality
  Worklist (MWL) server, and watch the real DICOM traffic on their ports.

1. ACTIVE TESTS  (Settings panel / "Run all tests")
  Ping            ICMP reachability of the server.
  Port check      TCP connect to the DICOM port (detects firewall / service down).
  C-ECHO          DICOM Verification - proves AE titles + port are accepted.
  Send test image (PACS)  Stores a small TEST^CONNECTIVITY image on the PACS.
  Query worklist  (MWL)   Sends a C-FIND like a modality and lists the worklist.
  The coloured cards show the latest result of each test.

2. MIRROR THE DICOM PORT  ("Start mirror")

  a) Passive capture  (default - nothing to install)
     Uses the packet capture built into Windows (raw sockets). No Npcap, no
     driver, no installation; Windows only requires Administrator rights, so the
     exe asks for elevation (UAC) when it starts.
     -> Copy the exe to the PACS / worklist server and run it there.
        Enter the server's DICOM port, press Start mirror. The modality and the
        server are NOT re-configured and the traffic is never touched.
     It sees all DICOM traffic to / from THIS PC on that port (all network
     cards + loopback). It can also run on a Windows modality console.
     Limits: it cannot see traffic between two OTHER machines (switch SPAN
     ports need a capture driver); IPv4 only; if Windows Firewall blocks the
     DICOM port, incoming packets are not delivered to the capture either.

  b) Relay mirror  (alternative, no admin)
     The tool listens on a port and forwards every byte unchanged to the real
     server. On the modality change the PACS / worklist IP to THIS PC's IP.

WHAT YOU SEE
  Flow line     - the latest DICOM activity between modality and server.
  PACS          - every image the modality sends and the PACS answer.
  Worklist      - every C-FIND query and every worklist item returned.
  Associations  - request / accept / reject (with reason), aborts, contexts.

MORE DETAILS (DICOM TAGS)
  Select a row and click "More details" (or double-click the row) to open the
  DICOM tag viewer: tag, description, VR, length and value of every element,
  with expandable sequences, search, copy value and save as text.

PORTABLE
  Single exe, no install. Settings are saved in settings.json and logs in the
  'logs' folder next to the exe.
"""


# =========================================================================== app
class App(tk.Tk):
    PAGES = (("pacs", "PACS"), ("mwl", "Worklist"), ("log", "Log"), ("help", "Help"))

    def __init__(self):
        super().__init__()
        self.base = app_dir()
        self.settings_path = os.path.join(self.base, "settings.json")
        self.settings = self._load_settings()
        self.title(f"{APP_NAME} v{__version__}  -  {CREDIT}" +
                   ("   [Administrator]" if is_admin() else ""))
        self.geometry(self.settings.get("geometry", "1400x920"))
        self.minsize(1180, 740)
        setup_style(self)
        self.q: queue.Queue = queue.Queue()
        self._open_log()

        # sidebar ----------------------------------------------------------
        side = tk.Frame(self, bg=C.SIDEBAR, width=210)
        side.pack(side="left", fill="y")
        side.pack_propagate(False)
        tk.Label(side, text="Modality", bg=C.SIDEBAR, fg="#ffffff",
                 font=(FONT, 15, "bold"), anchor="w").pack(fill="x", padx=18, pady=(20, 0))
        tk.Label(side, text="Connectivity Tester", bg=C.SIDEBAR, fg=C.SIDE_TEXT,
                 font=(FONT, 10), anchor="w").pack(fill="x", padx=18)
        tk.Label(side, text=f"v{__version__}", bg=C.SIDEBAR, fg="#7d8a9c",
                 font=(FONT, 8), anchor="w").pack(fill="x", padx=18, pady=(0, 18))
        self.nav: dict[str, tk.Frame] = {}
        for key, label in self.PAGES:
            self.nav[key] = self._nav_item(side, key, label)
        bottom = tk.Frame(side, bg=C.SIDEBAR)
        bottom.pack(side="bottom", fill="x", padx=18, pady=16)
        adm = is_admin()
        tk.Label(bottom, text=("● Administrator" if adm else "● Standard user"),
                 bg=C.SIDEBAR, fg=("#4ade80" if adm else "#fbbf24"), font=(FONT, 9),
                 anchor="w").pack(fill="x")
        if not adm:
            tk.Label(bottom, text="Passive capture needs\n'Run as administrator'",
                     bg=C.SIDEBAR, fg="#7d8a9c", font=(FONT, 8), justify="left",
                     anchor="w").pack(fill="x")
        tk.Frame(bottom, bg="#2b3648", height=1).pack(fill="x", pady=10)
        tk.Label(bottom, text=CREDIT, bg=C.SIDEBAR, fg=C.SIDE_TEXT, font=(FONT, 9, "bold"),
                 anchor="w").pack(fill="x")
        tk.Label(bottom, text=BUILT_WITH, bg=C.SIDEBAR, fg="#7d8a9c", font=(FONT, 8),
                 anchor="w").pack(fill="x")

        # content -------------------------------------------------------------
        content = tk.Frame(self, bg=C.BG)
        content.pack(side="left", fill="both", expand=True)
        self.status = tk.Label(content, text="", bg="#e9edf2", fg=C.MUTED, font=(FONT, 9),
                               anchor="w", padx=14, pady=4)
        self.status.pack(side="bottom", fill="x")
        stack = tk.Frame(content, bg=C.BG)
        stack.pack(fill="both", expand=True)
        stack.rowconfigure(0, weight=1)
        stack.columnconfigure(0, weight=1)
        self.pacs = PacsPanel(stack, self)
        self.mwl = WorklistPanel(stack, self)
        self.log_page = self._build_log_page(stack)
        self.help_page = self._build_help_page(stack)
        self.pages = {"pacs": self.pacs, "mwl": self.mwl, "log": self.log_page,
                      "help": self.help_page}
        for p in self.pages.values():
            p.grid(row=0, column=0, sticky="nsew")
        self.show_page(self.settings.get("page", "pacs"))

        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self.log(f"{APP_NAME} v{__version__} ({CREDIT}) started. Folder: {self.base}")
        self.log(f"This PC IP address(es): {', '.join(local_ips())}")
        self.after(100, self._poll)

    # ------------------------------------------------------------------ nav
    def _nav_item(self, side, key, label) -> tk.Frame:
        f = tk.Frame(side, bg=C.SIDEBAR, cursor="hand2")
        f.pack(fill="x", padx=10, pady=1)
        bar = tk.Frame(f, bg=C.SIDEBAR, width=3)
        bar.pack(side="left", fill="y")
        ic = tk.Label(f, text=ICONS.get(key, ""), bg=C.SIDEBAR, fg=C.SIDE_TEXT,
                      font=(ICON_FONT, 12), width=2)
        ic.pack(side="left", padx=(8, 4), pady=8)
        tx = tk.Label(f, text=label, bg=C.SIDEBAR, fg=C.SIDE_TEXT, font=(FONT, 10),
                      anchor="w")
        tx.pack(side="left", fill="x", expand=True)
        f.parts = (f, ic, tx)
        f.bar = bar
        for w in f.parts:
            w.bind("<Button-1>", lambda e, k=key: self.show_page(k))
            w.bind("<Enter>", lambda e, k=key: self._nav_hover(k, True))
            w.bind("<Leave>", lambda e, k=key: self._nav_hover(k, False))
        return f

    def _nav_paint(self, key, bg, fg, bar):
        f = self.nav[key]
        for w in f.parts:
            w.configure(bg=bg)
        f.parts[1].configure(fg=fg)
        f.parts[2].configure(fg=fg)
        f.bar.configure(bg=bar)

    def _nav_hover(self, key, inside):
        if key == self.current_page:
            return
        self._nav_paint(key, C.SIDE_HOVER if inside else C.SIDEBAR, C.SIDE_TEXT, C.SIDEBAR)

    def show_page(self, key: str) -> None:
        if key not in self.pages:
            key = "pacs"
        self.current_page = key
        for k in self.nav:
            if k == key:
                self._nav_paint(k, C.SIDE_SEL, "#ffffff", C.ACCENT)
            else:
                self._nav_paint(k, C.SIDEBAR, C.SIDE_TEXT, C.SIDEBAR)
        self.pages[key].tkraise()

    def _build_log_page(self, master) -> tk.Frame:
        page = tk.Frame(master, bg=C.BG, padx=18, pady=14)
        head = tk.Frame(page, bg=C.BG)
        head.pack(fill="x")
        ttk.Label(head, text="Log", style="H1.TLabel").pack(side="left")
        ttk.Button(head, text="Clear", command=lambda: self.t_log.delete("1.0", "end")).pack(
            side="right")
        ttk.Button(head, text="Open log folder",
                   command=lambda: os.startfile(os.path.join(self.base, "logs"))).pack(
            side="right", padx=6)
        c = card(page, padding=0)
        c.pack(fill="both", expand=True, pady=(12, 0))
        self.t_log = ScrolledText(c.inner, font=("Consolas", 9), wrap="word", bd=0,
                                  padx=10, pady=8, bg=C.CARD)
        self.t_log.pack(fill="both", expand=True)
        for tag, color in (("ok", C.SUCCESS[1]), ("error", C.FAILURE[1]),
                           ("warning", C.WARNING[1]), ("detail", C.MUTED),
                           ("info", C.TEXT)):
            self.t_log.tag_configure(tag, foreground=color)
        return page

    def _build_help_page(self, master) -> tk.Frame:
        page = tk.Frame(master, bg=C.BG, padx=18, pady=14)
        ttk.Label(page, text="Help", style="H1.TLabel").pack(anchor="w")
        c = card(page, padding=0)
        c.pack(fill="both", expand=True, pady=(12, 0))
        ht = ScrolledText(c.inner, font=("Consolas", 10), wrap="word", bd=0, padx=14,
                          pady=10, bg=C.CARD)
        ht.insert("1.0", HELP_TEXT)
        ht.config(state="disabled")
        ht.pack(fill="both", expand=True)
        return page

    # ------------------------------------------------------------------ infra
    def _load_settings(self) -> dict:
        try:
            with open(self.settings_path, encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return {}

    def _save_settings(self) -> None:
        data = {"pacs": self.pacs.get_settings(), "mwl": self.mwl.get_settings(),
                "geometry": self.geometry(), "page": self.current_page}
        try:
            with open(self.settings_path, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2)
        except OSError:
            pass

    def _open_log(self) -> None:
        self.logfile = None
        try:
            d = os.path.join(self.base, "logs")
            os.makedirs(d, exist_ok=True)
            self.logfile = open(os.path.join(d, f"modality_tester_{dt.date.today():%Y%m%d}.log"),
                                "a", encoding="utf-8", buffering=1)
        except OSError:
            pass

    def log(self, text: str, level: str = "info") -> None:
        """Thread-safe log."""
        self.q.put(("log", text, level, time.time()))

    def _write_log(self, text, level, t) -> None:
        stamp = dt.datetime.fromtimestamp(t).strftime("%Y-%m-%d %H:%M:%S")
        prefix = "" if level == "detail" else f"{stamp[11:]}  "
        self.t_log.insert("end", prefix + text + "\n", level)
        if int(self.t_log.index("end-1c").split(".")[0]) > 6000:
            self.t_log.delete("1.0", "1000.0")
        self.t_log.see("end")
        if level != "detail":
            fg = {"ok": C.SUCCESS[1], "error": C.FAILURE[1],
                  "warning": C.WARNING[1]}.get(level, C.MUTED)
            self.status.configure(text=f"{stamp[11:]}   {text.splitlines()[0][:220]}", fg=fg)
        if self.logfile:
            try:
                self.logfile.write(f"{stamp} [{level.upper():7}] {text}\n")
            except OSError:
                pass

    def run_bg(self, work, done) -> None:
        def runner():
            try:
                res = work()
            except Exception as exc:
                self.q.put(("log", f"Error: {friendly_error(exc)}", "error", time.time()))
                return
            self.q.put(("call", done, res))
        threading.Thread(target=runner, daemon=True).start()

    def _poll(self) -> None:
        try:
            for _ in range(2000):
                item = self.q.get_nowait()
                kind = item[0]
                try:
                    if kind == "log":
                        self._write_log(*item[1:])
                    elif kind == "call":
                        item[1](item[2])
                    elif kind == "event":
                        item[1].handle_event(item[2])
                except Exception as exc:
                    self._write_log(f"UI error: {exc}", "error", time.time())
        except queue.Empty:
            pass
        self.after(100, self._poll)

    def _on_close(self) -> None:
        self._save_settings()
        for p in (self.pacs, self.mwl):
            if p.monitor:
                try:
                    p.monitor.stop()
                except Exception:
                    pass
        if self.logfile:
            self.logfile.close()
        self.destroy()


def main() -> None:
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        pass
    App().mainloop()
