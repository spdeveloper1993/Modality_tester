"""Drive the GUI against the simulators, print table contents, save a screenshot."""
import os
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from simulators import start  # noqa: E402
from modality_tester import gui, net_tools as nt  # noqa: E402

out = sys.argv[1] if len(sys.argv) > 1 else "gui.png"
import ctypes; ctypes.windll.shcore.SetProcessDpiAwareness(1)
servers = start(41112, 41113, block=False)
gui.App._load_settings = lambda self: {}
app = gui.App()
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
    nt.c_echo("127.0.0.1", 42112, "WRONG_AE", "CT01")
    nt.mwl_query("127.0.0.1", 42113, "SIM_MWL", "CT01", nt.build_mwl_query())


threading.Thread(target=modality, daemon=True).start()
app.after(1500, p.do_echo)
app.after(1600, m.do_all)
app.after(1700, m.do_query)


def finish():
    for name, t in (("images", p.images), ("pacs assoc", p.assoc), ("queries", m.queries),
                    ("items", m.items)):
        print(f"--- {name}")
        for iid in t.tree.get_children():
            print("   ", t.tree.item(iid, "values"))
    print("--- counters", p.counters, m.counters)
    m.nb.select(m.items)
    app.nb.select(m)
    app.update()
    try:
        from PIL import ImageGrab
        x, y = app.winfo_rootx(), app.winfo_rooty()
        ImageGrab.grab((x, y, x + app.winfo_width(), y + app.winfo_height())).save(out)
        app.nb.select(p)
        app.update()
        time.sleep(0.3)
        ImageGrab.grab((x, y, x + app.winfo_width(), y + app.winfo_height())).save(
            out.replace(".png", "_pacs.png"))
    except Exception as exc:
        print("screenshot failed", exc)
    print("--- log\n" + app.t_log.get("1.0", "end"))
    for panel in (p, m):
        panel.monitor.stop()
    app.destroy()


app.after(7000, finish)
app.mainloop()
for s in servers:
    s.shutdown()


