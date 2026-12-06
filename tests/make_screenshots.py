"""Generate the README screenshots (docs/screenshots/*.png).

Runs the app against the local simulators in relay mode with synthetic demo
patients. This PC's real IP addresses are replaced with a sample address.

    python tests/make_screenshots.py
"""
import ctypes
import os
import sys
import threading
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from pydicom.uid import ExplicitVRLittleEndian  # noqa: E402
from pynetdicom import AE  # noqa: E402
from pynetdicom.sop_class import SecondaryCaptureImageStorage  # noqa: E402

import simulators  # noqa: E402
from modality_tester import gui, monitor, net_tools as nt  # noqa: E402

OUT = os.path.join(ROOT, "docs", "screenshots")
os.makedirs(OUT, exist_ok=True)
ctypes.windll.shcore.SetProcessDpiAwareness(1)

# sample addresses instead of this PC's real ones
DEMO_IPS = ["192.168.1.50"]
monitor.local_ips = lambda: list(DEMO_IPS)
gui.local_ips = lambda: list(DEMO_IPS)
gui.App._load_settings = lambda self: {}
gui.App._save_settings = lambda self: None

servers = simulators.start(41112, 41113, block=False)
app = gui.App()
app.geometry("1400x900+0+0")
app.attributes("-topmost", True)
p, m = app.pacs, app.mwl
for panel, port, ae, lp in ((p, 41112, "PACS_SCP", 42112), (m, 41113, "WORKLIST", 42113)):
    panel.v_host.set("127.0.0.1")
    panel.v_port.set(str(port))
    panel.v_called.set(ae)
    panel.v_calling.set("CT01")
    panel.v_listen.set(str(lp))
    panel.v_mode.set("relay")
    panel.toggle_monitor()
m.v_q_date.set("")
m.v_q_mod.set("CT")

PATIENTS = [("DOE^JOHN", "P001", "ACC1001", "CT CHEST W/O CONTRAST", 4),
            ("SMITH^JANE", "P002", "ACC1002", "CT ABDOMEN PELVIS", 3),
            ("GARCIA^MARIA", "P003", "ACC1003", "CT HEAD", 2)]


def modality():
    time.sleep(1)
    nt.c_echo("127.0.0.1", 42112, "PACS_SCP", "CT01")
    nt.mwl_query("127.0.0.1", 42113, "WORKLIST", "CT01", nt.build_mwl_query(modality="CT"))
    nt.mwl_query("127.0.0.1", 42113, "WORKLIST", "CT01", nt.build_mwl_query())
    ae = AE(ae_title="CT01")
    ae.add_requested_context(SecondaryCaptureImageStorage, ExplicitVRLittleEndian)
    for name, pid, acc, desc, n in PATIENTS:
        assoc = ae.associate("127.0.0.1", 42112, ae_title="PACS_SCP")
        series = None
        for i in range(n):
            ds = nt.make_test_image("CT01")
            if series is None:
                series = (ds.StudyInstanceUID, ds.SeriesInstanceUID)
            ds.StudyInstanceUID, ds.SeriesInstanceUID = series
            ds.PatientName, ds.PatientID, ds.AccessionNumber = name, pid, acc
            ds.StudyDescription, ds.SeriesDescription = desc, "AXIAL 5MM"
            ds.Modality = "CT"
            ds.PatientBirthDate, ds.PatientSex = "19800101", "O"
            ds.InstanceNumber = i + 1
            ds.PixelData = os.urandom(64 * 64)
            assoc.send_c_store(ds)
            time.sleep(0.05)
        assoc.release()


threading.Thread(target=modality, daemon=True).start()
app.after(1200, p.do_all)
app.after(1300, m.do_all)


def _print_window(widget):
    """Render the window itself with PrintWindow, so other windows that overlap
    it on screen never end up in the screenshot. Returns the client area."""
    from ctypes import wintypes
    from PIL import Image
    user32, gdi32 = ctypes.windll.user32, ctypes.windll.gdi32
    hwnd = int(widget.wm_frame(), 16)
    rect = wintypes.RECT()
    user32.GetWindowRect(hwnd, ctypes.byref(rect))
    w, h = rect.right - rect.left, rect.bottom - rect.top
    hdc = user32.GetWindowDC(hwnd)
    mdc = gdi32.CreateCompatibleDC(hdc)
    bmp = gdi32.CreateCompatibleBitmap(hdc, w, h)
    gdi32.SelectObject(mdc, bmp)
    user32.PrintWindow(hwnd, mdc, 2)  # PW_RENDERFULLCONTENT

    class BITMAPINFOHEADER(ctypes.Structure):
        _fields_ = [("biSize", wintypes.DWORD), ("biWidth", wintypes.LONG),
                    ("biHeight", wintypes.LONG), ("biPlanes", wintypes.WORD),
                    ("biBitCount", wintypes.WORD), ("biCompression", wintypes.DWORD),
                    ("biSizeImage", wintypes.DWORD), ("biXPelsPerMeter", wintypes.LONG),
                    ("biYPelsPerMeter", wintypes.LONG), ("biClrUsed", wintypes.DWORD),
                    ("biClrImportant", wintypes.DWORD)]
    bi = BITMAPINFOHEADER(ctypes.sizeof(BITMAPINFOHEADER), w, -h, 1, 32, 0, 0, 0, 0, 0, 0)
    buf = ctypes.create_string_buffer(w * h * 4)
    gdi32.GetDIBits(mdc, bmp, 0, h, buf, ctypes.byref(bi), 0)
    gdi32.DeleteObject(bmp)
    gdi32.DeleteDC(mdc)
    user32.ReleaseDC(hwnd, hdc)
    img = Image.frombuffer("RGB", (w, h), buf, "raw", "BGRX", 0, 1)
    # crop to the client area (drop the window frame and title bar)
    cx, cy = widget.winfo_rootx() - rect.left, widget.winfo_rooty() - rect.top
    return img.crop((cx, cy, cx + widget.winfo_width(), cy + widget.winfo_height()))


def grab(widget, name):
    widget.update()
    time.sleep(0.5)
    widget.update()
    _print_window(widget).save(os.path.join(OUT, name))
    print("saved", name)


def shoot():
    # 1. PACS page, settings collapsed, a stored image selected
    p.toggle_settings()
    app.show_page("pacs")
    rows = p.images.tree.get_children()
    p.images.tree.selection_set(rows[1])
    grab(app, "pacs.png")
    # 2. Worklist page, settings open, items tab
    app.show_page("mwl")
    m.nb.select(m.items)
    m.items.tree.selection_set(m.items.tree.get_children()[0])
    grab(app, "worklist.png")
    # 3. Associations on the PACS page
    app.show_page("pacs")
    p.nb.select(p.assoc)
    p.assoc.tree.selection_set(p.assoc.tree.get_children()[1])
    grab(app, "associations.png")
    # 4. DICOM tag viewer for a worklist item
    m.open_details(m.items)
    viewer = [w for w in m.winfo_children() if isinstance(w, gui.TagViewer)][-1]
    viewer.geometry("1000x620+40+40")
    viewer.attributes("-topmost", True)
    grab(viewer, "tag_viewer.png")
    viewer.destroy()
    for panel in (p, m):
        panel.monitor.stop()
    app.destroy()


app.after(7000, shoot)
app.mainloop()
for s in servers:
    s.shutdown()
