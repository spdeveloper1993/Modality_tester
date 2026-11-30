"""Tkinter user interface for the Modality Connectivity Tester."""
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
from tkinter import filedialog, messagebox, ttk
from tkinter.scrolledtext import ScrolledText

from pydicom.uid import UID

from . import APP_NAME, BUILT_WITH, CREDIT, __version__
from . import net_tools  # noqa: F401  (fail fast at start-up if packaging is broken)
from .dicom_stream import status_category, status_text
from .monitor import (ALL_INTERFACES, RawCaptureMonitor, RelayMonitor, capture_available,
                      capture_interfaces, local_ips)


# --------------------------------------------------------------------------- utils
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

    def walk(d, prefix=""):
        for elem in d:
            try:
                if elem.VR == "SQ":
                    for item in elem.value or []:
                        walk(item, prefix)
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


# --------------------------------------------------------------------------- table
class Table(ttk.Frame):
    """Treeview with scrollbars, colouring tags and CSV export."""

    def __init__(self, master, columns: list[tuple[str, int]], on_select=None, height=10):
        super().__init__(master)
        self.columns = [c for c, _ in columns]
        self.tree = ttk.Treeview(self, columns=self.columns, show="headings",
                                 height=height, selectmode="browse")
        for name, width in columns:
            self.tree.heading(name, text=name)
            self.tree.column(name, width=width, minwidth=40, stretch=True, anchor="w")
        ys = ttk.Scrollbar(self, orient="vertical", command=self.tree.yview)
        xs = ttk.Scrollbar(self, orient="horizontal", command=self.tree.xview)
        self.tree.configure(yscrollcommand=ys.set, xscrollcommand=xs.set)
        self.tree.grid(row=0, column=0, sticky="nsew")
        ys.grid(row=0, column=1, sticky="ns")
        xs.grid(row=1, column=0, sticky="ew")
        self.rowconfigure(0, weight=1)
        self.columnconfigure(0, weight=1)
        self.tree.tag_configure("success", background="#d8f3dc")
        self.tree.tag_configure("failure", background="#f8d7da")
        self.tree.tag_configure("warning", background="#fff3cd")
        self.tree.tag_configure("pending", background="#e7f1ff")
        self.tree.tag_configure("info", background="")
        self.details: dict[str, str] = {}
        self._seq = 0
        if on_select:
            self.tree.bind("<<TreeviewSelect>>",
                           lambda e: on_select(self.details.get(self.selected() or "", "")))

    def selected(self):
        sel = self.tree.selection()
        return sel[0] if sel else None

    def add(self, values, iid=None, tag="info", detail="", top=False) -> str:
        if iid is None or self.tree.exists(iid):
            self._seq += 1
            iid = f"{iid or 'row'}#{self._seq}"
        self.tree.insert("", 0 if top else "end", iid=iid, values=values, tags=(tag,))
        if detail:
            self.details[iid] = detail
        if not top:
            self.tree.see(iid)
        return iid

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


# --------------------------------------------------------------------------- panel
class ServicePanel(ttk.Frame):
    KIND = ""
    SERVICE = ""
    DEFAULT_PORT = 104

    def __init__(self, master, app: "App"):
        super().__init__(master, padding=6)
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
        self.v_iface = tk.StringVar(value=cfg.get("iface", ALL_INTERFACES))
        self.v_capip = tk.StringVar(value=cfg.get("capip", ""))
        self.monitor = None
        self.assoc_rows: dict[str, str] = {}
        self.counters: dict[str, int] = {}
        self._build()

    # ---------------------------------------------------------------- settings
    def get_settings(self) -> dict:
        return {"host": self.v_host.get(), "port": self.v_port.get(),
                "called": self.v_called.get(), "calling": self.v_calling.get(),
                "timeout": self.v_timeout.get(), "mirror_mode": self.v_mode.get(),
                "listen": self.v_listen.get(), "capip": self.v_capip.get(),
                "iface": self.v_iface.get()}

    # ---------------------------------------------------------------- layout
    def _build(self) -> None:
        top = ttk.Frame(self)
        top.pack(fill="x")

        tgt = ttk.LabelFrame(top, text=f"1. {self.SERVICE} server (target)", padding=6)
        tgt.pack(side="left", fill="both", expand=True, padx=(0, 6))
        r = 0
        for label, var, w in (("Host / IP", self.v_host, 18), ("DICOM port", self.v_port, 7),
                              (f"{self.SERVICE} AE title (Called)", self.v_called, 16),
                              ("Modality AE title (Calling)", self.v_calling, 16),
                              ("Timeout (s)", self.v_timeout, 5)):
            ttk.Label(tgt, text=label).grid(row=r // 2, column=(r % 2) * 2, sticky="e",
                                            padx=3, pady=2)
            ttk.Entry(tgt, textvariable=var, width=w).grid(row=r // 2, column=(r % 2) * 2 + 1,
                                                           sticky="w", padx=3, pady=2)
            r += 1
        btns = ttk.Frame(tgt)
        btns.grid(row=3, column=0, columnspan=4, sticky="w", pady=(6, 0))
        ttk.Button(btns, text="Ping", command=self.do_ping).pack(side="left", padx=2)
        ttk.Button(btns, text="Port check", command=self.do_port).pack(side="left", padx=2)
        ttk.Button(btns, text="C-ECHO", command=self.do_echo).pack(side="left", padx=2)
        ttk.Button(btns, text="Run all", command=self.do_all).pack(side="left", padx=2)
        self._extra_buttons(btns)
        self._extra_target(tgt)

        mon = ttk.LabelFrame(top, text=f"2. Mirror {self.SERVICE} DICOM port (monitor)",
                             padding=6)
        mon.pack(side="left", fill="both", expand=True)
        ttk.Radiobutton(mon, text="Passive capture - built into Windows, nothing to install "
                                  "(run on the server PC)", variable=self.v_mode,
                        value="capture", command=self._mode_changed).grid(
            row=0, column=0, columnspan=4, sticky="w")
        ttk.Label(mon, text="Interface").grid(row=1, column=0, sticky="e", padx=3)
        self.cb_iface = ttk.Combobox(mon, textvariable=self.v_iface, width=36)
        self.cb_iface.grid(row=1, column=1, columnspan=2, sticky="w")
        self.b_refresh = ttk.Button(mon, text="↻", width=3, command=self._load_ifaces)
        self.b_refresh.grid(row=1, column=3, sticky="w")
        ttk.Label(mon, text="Server IP filter").grid(row=2, column=0, sticky="e", padx=3)
        self.e_capip = ttk.Entry(mon, textvariable=self.v_capip, width=18)
        self.e_capip.grid(row=2, column=1, sticky="w")
        ttk.Label(mon, text="(blank = any IP; capture uses the DICOM port above)",
                  foreground="#555").grid(row=2, column=2, columnspan=2, sticky="w", padx=6)
        ttk.Radiobutton(mon, text="Relay mirror (alternative) - point modality to this PC",
                        variable=self.v_mode, value="relay",
                        command=self._mode_changed).grid(row=3, column=0, columnspan=4,
                                                         sticky="w", pady=(4, 0))
        ttk.Label(mon, text="Listen port").grid(row=4, column=0, sticky="e", padx=3)
        self.e_listen = ttk.Entry(mon, textvariable=self.v_listen, width=7)
        self.e_listen.grid(row=4, column=1, sticky="w")
        self.l_myip = ttk.Label(mon, text="", foreground="#555")
        self.l_myip.grid(row=4, column=2, columnspan=2, sticky="w", padx=6)
        bar = ttk.Frame(mon)
        bar.grid(row=5, column=0, columnspan=4, sticky="we", pady=(6, 0))
        self.b_start = ttk.Button(bar, text="▶ Start mirror", command=self.toggle_monitor)
        self.b_start.pack(side="left")
        self.l_state = tk.Label(bar, text="  STOPPED  ", bg="#999", fg="white",
                                font=("Segoe UI", 9, "bold"))
        self.l_state.pack(side="left", padx=8)
        self.l_counts = ttk.Label(self, text="", font=("Segoe UI", 9, "bold"))
        self.l_counts.pack(fill="x", pady=(6, 2))

        # results area
        pw = ttk.PanedWindow(self, orient="horizontal")
        pw.pack(fill="both", expand=True)
        self.nb = ttk.Notebook(pw)
        pw.add(self.nb, weight=3)
        det = ttk.LabelFrame(pw, text="Details (select a row)", padding=2)
        pw.add(det, weight=1)
        self.t_detail = ScrolledText(det, width=50, font=("Consolas", 9), wrap="none")
        self.t_detail.pack(fill="both", expand=True)
        self._build_results()

        self.assoc = Table(self.nb, [("Time", 70), ("Client (modality)", 140),
                                     ("Calling AE", 100), ("Called AE", 100),
                                     ("Result", 220), ("Closed", 160)],
                           on_select=self.show_detail)
        self.nb.add(self.assoc, text="Associations")
        tools = ttk.Frame(self)
        tools.pack(fill="x", pady=(4, 0))
        ttk.Button(tools, text="Export current table to CSV",
                   command=self._export_current).pack(side="left")
        ttk.Button(tools, text="Clear results", command=self.clear).pack(side="left", padx=4)
        self._mode_changed()
        self._update_counts()
        self.l_myip.config(text="This PC: " + ", ".join(local_ips()))

    def _extra_buttons(self, frame) -> None:
        pass

    def _extra_target(self, frame) -> None:
        pass

    def _build_results(self) -> None:
        raise NotImplementedError

    def _export_current(self) -> None:
        w = self.nametowidget(self.nb.select())
        if isinstance(w, Table):
            w.export_csv(f"{self.KIND}_{self.nb.tab(self.nb.select(), 'text')}")

    def clear(self) -> None:
        for tab in self.nb.tabs():
            w = self.nametowidget(tab)
            if isinstance(w, Table):
                w.clear()
        self.assoc_rows.clear()
        self.counters = {k: 0 for k in self.counters}
        self._update_counts()
        self.show_detail("")

    def show_detail(self, text: str) -> None:
        self.t_detail.delete("1.0", "end")
        self.t_detail.insert("1.0", text)

    def _mode_changed(self) -> None:
        relay = self.v_mode.get() == "relay"
        self.e_listen.config(state="normal" if relay else "disabled")
        self.cb_iface.config(state="disabled" if relay else "normal")
        self.e_capip.config(state="disabled" if relay else "normal")
        self.b_refresh.config(state="disabled" if relay else "normal")
        if not relay and not self.cb_iface.cget("values"):
            self._load_ifaces()

    def _load_ifaces(self) -> None:
        values = capture_interfaces()
        self.cb_iface.config(values=values)
        if not self.v_iface.get():
            self.v_iface.set(ALL_INTERFACES)

    # ---------------------------------------------------------------- params
    def _target(self):
        host = normalize_host(self.v_host.get())
        if not host:
            messagebox.showwarning(APP_NAME, f"Enter the {self.SERVICE} host / IP first.")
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

    def _report(self, title: str):
        def cb(res):
            ok, text = res[0], res[1]
            first, _, rest = text.partition("\n")
            self.app.log(f"[{self.SERVICE}] {first}", "ok" if ok else "error")
            if rest.strip():
                self.app.log(rest.rstrip(), "detail")
        return cb

    # ---------------------------------------------------------------- actions
    def do_ping(self):
        t = self._target()
        if t:
            from .net_tools import ping
            self.app.log(f"[{self.SERVICE}] Pinging {t[0]} ...")
            self.app.run_bg(lambda: ping(t[0]), self._report("Ping"))

    def do_port(self):
        t = self._target()
        if t:
            from .net_tools import tcp_check
            self.app.run_bg(lambda: tcp_check(t[0], t[1], min(t[4], 10)),
                            self._report("Port"))

    def do_echo(self):
        t = self._target()
        if t:
            from .net_tools import c_echo
            self.app.log(f"[{self.SERVICE}] C-ECHO {t[3]} -> {t[2]}@{t[0]}:{t[1]} ...")
            self.app.run_bg(lambda: c_echo(*t[:4], timeout=t[4]), self._report("Echo"))

    def do_all(self):
        t = self._target()
        if not t:
            return
        from .net_tools import c_echo, ping, tcp_check
        self.app.log(f"[{self.SERVICE}] Running Ping + Port check + C-ECHO against "
                     f"{t[2]}@{t[0]}:{t[1]} ...")

        def work():
            res = [ping(t[0], count=2), tcp_check(t[0], t[1], min(t[4], 10))]
            res.append(c_echo(*t[:4], timeout=t[4]) if res[1][0] else
                       (False, "C-ECHO skipped (port not reachable)"))
            return res

        def done(results):
            for r in results:
                self._report("")(r)
            verdict = all(r[0] for r in results)
            self.app.log(f"[{self.SERVICE}] Overall: {'PASS' if verdict else 'FAIL'}",
                         "ok" if verdict else "error")
        self.app.run_bg(work, done)

    # ---------------------------------------------------------------- monitor
    def toggle_monitor(self):
        if self.monitor:
            mon, self.monitor = self.monitor, None
            threading.Thread(target=mon.stop, daemon=True).start()
            self.b_start.config(text="▶ Start mirror")
            self.l_state.config(text="  STOPPED  ", bg="#999")
            return
        emit = lambda ev: self.app.q.put(("event", self, ev))  # noqa: E731
        try:
            if self.v_mode.get() == "relay":
                t = self._target()
                if not t:
                    return
                listen = int(self.v_listen.get() or t[1])
                mon = RelayMonitor("0.0.0.0", listen, t[0], t[1], emit,
                                   connect_timeout=t[4])
                if t[0] in local_ips() + ["127.0.0.1", "localhost"] and listen == t[1]:
                    raise ValueError("Target server is this PC and listen port equals the "
                                     "server port - choose another listen port or use "
                                     "Passive capture.")
            else:
                port = int(self.v_port.get())
                capip = normalize_host(self.v_capip.get())
                if capip.startswith("!"):
                    raise ValueError("Server IP filter: " + capip[1:])
                mon = RawCaptureMonitor(self.v_iface.get(), port, capip, emit)
            mon.start()
        except Exception as exc:
            self.app.log(f"[{self.SERVICE}] Mirror start failed: {exc}", "error")
            messagebox.showerror(APP_NAME, str(exc))
            return
        self.monitor = mon
        self.b_start.config(text="■ Stop mirror")
        self.l_state.config(text="  MIRRORING  ", bg="#1b8a3a")
        if self.v_mode.get() == "relay":
            self.app.log(f"[{self.SERVICE}] Configure the modality's {self.SERVICE} node as: "
                         f"IP {', '.join(local_ips())}  port {self.v_listen.get()}  AE title "
                         f"{self.v_called.get() or '(unchanged)'}", "ok")
        else:
            self.app.log(f"[{self.SERVICE}] Watching DICOM port {self.v_port.get()} on this PC - "
                         f"now send images / worklist queries from the modality", "ok")

    # ---------------------------------------------------------------- events
    def _count(self, key: str, n: int = 1):
        self.counters[key] = self.counters.get(key, 0) + n

    def _update_counts(self):
        self.l_counts.config(text="   |   ".join(f"{k}: {v}" for k, v in self.counters.items()))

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
        elif et == "conn_error":
            if row:
                self.assoc.set(row, "Result", "Relay could not reach server")
                self.assoc.tag(row, "failure")
            self.app.log(f"[{S}] {ev['text']}", "error")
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
        elif et == "assoc_rj":
            self._count("Rejected")
            txt = f"REJECTED: {ev['reason']} ({ev['result']}, {ev['source']})"
            if row:
                self.assoc.set(row, "Result", txt)
                self.assoc.tag(row, "failure")
            self.app.log(f"[{S}] A-ASSOCIATE-RJ {ev['called']} rejected {ev['calling']}: "
                         f"{ev['reason']} - check AE title configuration", "error")
        elif et in ("release_rq", "release_rp"):
            if et == "release_rp" and row:
                self.assoc.append_detail(row, "\nAssociation released normally\n")
        elif et == "abort":
            if row:
                self.assoc.set(row, "Result", f"ABORTED by {ev['source']} ({ev['reason']})")
                self.assoc.tag(row, "failure")
            self.app.log(f"[{S}] A-ABORT from {ev['source']}: {ev['reason']}", "error")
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
                else:
                    cat = status_category(ev["status"])
                    self.app.log(f"[{S}] C-ECHO response: {status_text(ev['status'])}",
                                 "ok" if cat == "success" else "error")
                    self._count("Echoes")
            else:
                self.handle_dimse(ev)
        self._update_counts()

    def handle_dimse(self, ev: dict) -> None:
        self.app.log(f"[{self.SERVICE}] {ev['command']} {ev['calling']} -> {ev['called']} "
                     f"{status_text(ev['status'])}")


# --------------------------------------------------------------------------- PACS
class PacsPanel(ServicePanel):
    KIND = "pacs"
    SERVICE = "PACS"
    DEFAULT_PORT = 104

    def _extra_buttons(self, frame):
        ttk.Button(frame, text="Send test image", command=self.do_store).pack(
            side="left", padx=(12, 2))

    def _build_results(self):
        self.counters = {"Associations": 0, "Images sent": 0, "Stored OK": 0,
                         "Warnings": 0, "Failed": 0, "Rejected": 0, "Echoes": 0}
        self.images = Table(self.nb, [
            ("Time", 70), ("Calling AE", 95), ("Called AE", 95), ("Patient Name", 150),
            ("Patient ID", 95), ("Accession", 95), ("Modality", 60), ("Study Date", 80),
            ("Study Description", 160), ("Series", 50), ("Image", 50),
            ("SOP Class", 170), ("Size", 70), ("Duration", 65), ("Status", 200)],
            on_select=self.show_detail, height=14)
        self.nb.add(self.images, text="Images received by PACS")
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
        self.app.run_bg(lambda: send_test_image(*t[:4], timeout=t[4]), self._report("Store"))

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
                      f"Data set size: {fmt_size(ev['ds_size'])}\n\n"
                      f"--- Header (pixel data omitted) ---\n{dump(ds)}\n")
            self.img_rows[key] = self.images.add((
                ts_now(ev["time"]), ev["calling"], ev["called"], sval(ds, "PatientName"),
                sval(ds, "PatientID"), sval(ds, "AccessionNumber"), sval(ds, "Modality"),
                fmt_date(sval(ds, "StudyDate")), sval(ds, "StudyDescription"),
                sval(ds, "SeriesNumber"), sval(ds, "InstanceNumber"),
                uid_name(ev["sop_class"]), fmt_size(ev["ds_size"]),
                f"{ev['duration']:.2f}s", "Sent - waiting for PACS response"),
                iid=f"img-{ev['conn']}-{ev['msg_id']}", tag="pending", detail=detail)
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
        else:
            super().handle_dimse(ev)


# --------------------------------------------------------------------------- Worklist
class WorklistPanel(ServicePanel):
    KIND = "mwl"
    SERVICE = "Worklist"
    DEFAULT_PORT = 104

    def _extra_target(self, frame):
        cfg = self.app.settings.get(self.KIND, {})
        self.v_q_mod = tk.StringVar(value=cfg.get("q_mod", ""))
        self.v_q_station = tk.StringVar(value=cfg.get("q_station", ""))
        self.v_q_date = tk.StringVar(value=cfg.get("q_date", "TODAY"))
        self.v_q_name = tk.StringVar(value="")
        f = ttk.LabelFrame(frame, text="Worklist query filters (blank = any)", padding=4)
        f.grid(row=4, column=0, columnspan=4, sticky="we", pady=(6, 0))
        for i, (label, var, w) in enumerate((
                ("Modality", self.v_q_mod, 6), ("Station AE", self.v_q_station, 14),
                ("Date (YYYYMMDD / TODAY / range a-b)", self.v_q_date, 18),
                ("Patient name", self.v_q_name, 14))):
            ttk.Label(f, text=label).grid(row=i // 2, column=(i % 2) * 2, sticky="e", padx=3)
            ttk.Entry(f, textvariable=var, width=w).grid(row=i // 2, column=(i % 2) * 2 + 1,
                                                         sticky="w", padx=3, pady=1)

    def get_settings(self):
        d = super().get_settings()
        d.update(q_mod=self.v_q_mod.get(), q_station=self.v_q_station.get(),
                 q_date=self.v_q_date.get())
        return d

    def _extra_buttons(self, frame):
        ttk.Button(frame, text="Query worklist", command=self.do_query).pack(
            side="left", padx=(12, 2))

    def _build_results(self):
        self.counters = {"Associations": 0, "Queries": 0, "Worklist items returned": 0,
                         "Failed": 0, "Rejected": 0, "Echoes": 0}
        self.queries = Table(self.nb, [
            ("Time", 70), ("Client (modality)", 130), ("Calling AE", 100),
            ("Called AE", 100), ("Query keys", 380), ("Items", 50), ("Duration", 65),
            ("Status", 180)], on_select=self.show_detail, height=8)
        self.items = Table(self.nb, [
            ("Time", 70), ("Source", 150), ("Patient Name", 150), ("Patient ID", 95),
            ("Birth Date", 80), ("Sex", 35), ("Accession", 95), ("Requested Proc ID", 95),
            ("Procedure Description", 170), ("Modality", 60), ("Station AE", 90),
            ("Sched. Date", 80), ("Sched. Time", 65), ("Referring Physician", 130),
            ("Study Instance UID", 220)], on_select=self.show_detail, height=14)
        self.nb.add(self.queries, text="Queries received by worklist server")
        self.nb.add(self.items, text="Worklist sent to modality")
        self.q_rows: dict[tuple, str] = {}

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
            sval(ds, "RequestedProcedureDescription") or sval(sps, "ScheduledProcedureStepDescription"),
            sval(sps, "Modality"), sval(sps, "ScheduledStationAETitle"),
            fmt_date(sval(sps, "ScheduledProcedureStepStartDate")),
            fmt_time(sval(sps, "ScheduledProcedureStepStartTime")),
            sval(ds, "ReferringPhysicianName"), sval(ds, "StudyInstanceUID")),
            iid="item", tag="success", detail=f"Worklist item ({source})\n\n{dump(ds)}\n")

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
                        f"SOP Class: {uid_name(ev['sop_class'])}\n\n"
                        f"--- Query identifier ---\n{dump(ds)}\n"))
            self._q_start = getattr(self, "_q_start", {})
            self._q_start[key] = ev["time"]
            self.app.log(f"[Worklist] C-FIND query from {ev['calling']} ({ev['client']}): "
                         f"{keys}")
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
            else:
                self.q_rows.pop(key, None)
                start = getattr(self, "_q_start", {}).pop(key, ev["time"])
                txt = status_text(ev["status"])
                if cat not in ("success", "warning"):
                    self._count("Failed")
                if row:
                    n = self.queries.get(row, "Items")
                    self.queries.set(row, "Status", txt)
                    self.queries.set(row, "Duration", f"{ev['time'] - start:.2f}s")
                    self.queries.tag(row, cat if cat != "success" or n not in ("0", 0)
                                     else "warning")
                    self.queries.append_detail(row, f"\nFinal C-FIND-RSP: {txt}, "
                                                    f"{n} item(s) returned\n")
                self.app.log(f"[Worklist] Query from {ev['calling']} finished: {txt}, "
                             f"{self.queries.get(row, 'Items') if row else '?'} item(s) "
                             f"sent to modality", "ok" if cat == "success" else "error")
        else:
            super().handle_dimse(ev)


# --------------------------------------------------------------------------- misc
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


HELP_TEXT = f"""{APP_NAME} v{__version__}
{CREDIT}  |  {BUILT_WITH}

PURPOSE
  Verify modality connectivity to the PACS (image storage) and to the Modality
  Worklist (MWL) server, and watch the real DICOM traffic on their ports.

1. ACTIVE TESTS (left box on each tab)
  Ping            ICMP reachability of the server.
  Port check      TCP connect to the DICOM port (detects firewall / service down).
  C-ECHO          DICOM Verification - proves AE titles + port are accepted.
  Send test image (PACS)  Stores a small TEST^CONNECTIVITY image on the PACS.
  Query worklist  (MWL)   Sends a C-FIND like a modality and lists the worklist.

2. MIRROR THE DICOM PORT (right box)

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
     If capture starts in the middle of an association, decoding starts at the
     next DICOM message.

  b) Relay mirror  (alternative, no admin)
     The tool listens on a port and forwards every byte unchanged to the real
     server. On the modality change the PACS / worklist IP to THIS PC's IP.
     The server then sees connections from this PC's IP.

WHAT YOU SEE
  PACS tab      - every image the modality sends (patient, accession, SOP class,
                  size) and whether the PACS answered Success / Warning / Failure.
  Worklist tab  - every C-FIND query the modality sends (with its matching keys)
                  and every worklist item the server returns to the modality.
  Associations  - A-ASSOCIATE request / accept / reject (with reason), aborts,
                  proposed and accepted presentation contexts / transfer syntaxes.
  Select any row to see the full DICOM header in the Details pane.

PORTABLE
  Single exe, no install. Settings are saved in settings.json and logs in the
  'logs' folder next to the exe.
"""


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.base = app_dir()
        self.settings_path = os.path.join(self.base, "settings.json")
        self.settings = self._load_settings()
        self.title(f"{APP_NAME} v{__version__}  -  {CREDIT}" +
                   ("   [Administrator]" if is_admin() else ""))
        footer = ttk.Frame(self, padding=(6, 0, 6, 3))
        footer.pack(side="bottom", fill="x")
        ttk.Label(footer, text=f"{APP_NAME} v{__version__}  |  {CREDIT}  |  {BUILT_WITH}",
                  foreground="#555").pack(side="right")
        self.geometry(self.settings.get("geometry", "1360x900"))
        self.minsize(1100, 700)
        try:
            ttk.Style(self).theme_use("vista")
        except tk.TclError:
            pass
        self.q: queue.Queue = queue.Queue()
        self._open_log()

        pw = self.main_pw = ttk.PanedWindow(self, orient="vertical")
        pw.pack(fill="both", expand=True, padx=4, pady=4)
        self.nb = ttk.Notebook(pw)
        pw.add(self.nb, weight=4)
        self.pacs = PacsPanel(self.nb, self)
        self.mwl = WorklistPanel(self.nb, self)
        self.nb.add(self.pacs, text="  PACS - Image transfer  ")
        self.nb.add(self.mwl, text="  Modality Worklist  ")
        helpf = ttk.Frame(self.nb, padding=8)
        ht = ScrolledText(helpf, font=("Consolas", 10), wrap="word")
        ht.insert("1.0", HELP_TEXT)
        ht.config(state="disabled")
        ht.pack(fill="both", expand=True)
        self.nb.add(helpf, text="  Help  ")

        logf = ttk.LabelFrame(pw, text="Log", padding=2)
        pw.add(logf, weight=1)
        self.t_log = ScrolledText(logf, height=6, font=("Consolas", 9), wrap="word")
        self.t_log.pack(fill="both", expand=True)
        for tag, color in (("ok", "#137333"), ("error", "#c5221f"), ("warning", "#b06000"),
                           ("detail", "#666666"), ("info", "#000000")):
            self.t_log.tag_configure(tag, foreground=color)
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self.log(f"{APP_NAME} v{__version__} ({CREDIT}) started. Folder: {self.base}")
        self.log(f"This PC IP address(es): {', '.join(local_ips())}")
        self.after(100, self._poll)
        self.after(300, self._place_sash)

    def _place_sash(self) -> None:
        """Give the results tables ~75% of the height and the log the rest."""
        self.update_idletasks()
        h = self.main_pw.winfo_height()
        frac = self.settings.get("sash_frac", 0.75)
        try:
            frac = min(max(float(frac), 0.4), 0.92)
        except (TypeError, ValueError):
            frac = 0.75
        if h > 100:
            self.main_pw.sashpos(0, int(h * frac))

    # ------------------------------------------------------------------ infra
    def _load_settings(self) -> dict:
        try:
            with open(self.settings_path, encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return {}

    def _save_settings(self) -> None:
        data = {"pacs": self.pacs.get_settings(), "mwl": self.mwl.get_settings(),
                "geometry": self.geometry()}
        try:
            h = self.main_pw.winfo_height()
            if h > 100:
                data["sash_frac"] = round(self.main_pw.sashpos(0) / h, 3)
        except tk.TclError:
            pass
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
