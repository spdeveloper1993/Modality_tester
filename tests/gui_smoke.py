"""Drive the GUI against the simulators (relay mode), print table contents and
save screenshots of the PACS page, Worklist page and the DICOM tag viewer."""
import ctypes
import os
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from simulators import start  # noqa: E402
from modality_tester import gui, net_tools as nt  # noqa: E402

ctypes.windll.shcore.SetProcessDpiAwareness(1)
out = sys.argv[1] if len(sys.argv) > 1 else "gui.png"
servers = start(41112, 41113, block=False)
gui.App._load_settings = lambda self: {}
gui.App._save_settings = lambda self: None
app = gui.App()
app.geometry("1400x920+0+0")
app.attributes("-topmost", True)
p, m = app.pacs, app.mwl
for panel, port, ae, lp in ((p, 41112, "SIM_PACS", 42112), (m, 41113, "SIM_MWL", 42113)):
    panel.v_host.set("127.0.01")
    panel.v_port.set(str(port))
    panel.v_called.set(ae)
    panel.v_calling.set("TESTGUI")
    panel.v_listen.set(str(lp))
    panel.v_mode.set("relay")
    panel.toggle_monitor()
m.v_q_date.set("")


def modality():
    time.sleep(1)
    nt.c_echo("127.0.0.1", 42112, "SIM_PACS", "CT01")
    for _ in range(3):
        nt.send_test_image("127.0.0.1", 42112, "SIM_PACS", "CT01")
    nt.mwl_query("127.0.0.1", 42113, "SIM_MWL", "CT01", nt.build_mwl_query())


threading.Thread(target=modality, daemon=True).start()
app.after(1500, p.do_all)
app.after(1600, m.do_all)
app.after(1700, m.do_query)


def grab(path):
    from PIL import ImageGrab
    app.update()
    time.sleep(0.4)
    app.update()
    x, y = app.winfo_rootx(), app.winfo_rooty()
    ImageGrab.grab((x, y, x + app.winfo_width(), y + app.winfo_height())).save(path)


def finish():
    for name, t in (("images", p.images), ("pacs assoc", p.assoc), ("queries", m.queries),
                    ("items", m.items)):
        print(f"--- {name}")
        for iid in t.tree.get_children():
            print("   ", t.tree.item(iid, "values")[:6], "datasets:",
                  [lbl for lbl, _ in t.datasets.get(iid, [])])
    print("--- counters", p.counters, m.counters)
    try:
        p.toggle_settings()  # collapse settings to show more results
        first = p.images.tree.get_children()[0]
        p.images.tree.selection_set(first)
        grab(out)
        app.show_page("mwl")
        m.nb.select(m.items)
        m.items.tree.selection_set(m.items.tree.get_children()[0])
        grab(out.replace(".png", "_mwl.png"))
        m.open_details(m.items)
        viewer = [w for w in m.winfo_children() if isinstance(w, gui.TagViewer)][-1]
        viewer.geometry("980x640+60+60")
        viewer.attributes("-topmost", True)
        viewer.update()
        time.sleep(0.4)
        viewer.update()
        from PIL import ImageGrab
        vx, vy = viewer.winfo_rootx(), viewer.winfo_rooty()
        ImageGrab.grab((vx, vy, vx + viewer.winfo_width(),
                        vy + viewer.winfo_height())).save(out.replace(".png", "_tags.png"))
        tree, _ = viewer.trees[0]
        print("tag viewer rows:", len(tree.get_children()), "first:",
              tree.item(tree.get_children()[0], "text"), tree.item(tree.get_children()[0],
                                                                  "values"))
        viewer.v_search.set("modality")
        print("search 'modality' ->", viewer.l_count.cget("text"))
        viewer.destroy()
    except Exception as exc:
        import traceback
        traceback.print_exc()
    print("--- status:", app.status.cget("text"))
    print("--- cards:", p.card_ping.l_value.cget("text"), p.card_port.l_value.cget("text"),
          p.card_echo.l_value.cget("text"), p.card_mirror.l_value.cget("text"))
    print("--- UI errors:", [ln for ln in app.t_log.get("1.0", "end").splitlines()
                             if "UI error" in ln])
    for panel in (p, m):
        panel.monitor.stop()
    app.destroy()


app.after(7000, finish)
app.mainloop()
for s in servers:
    s.shutdown()
