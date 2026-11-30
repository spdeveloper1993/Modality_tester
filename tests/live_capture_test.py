"""LIVE passive-capture test (must run as Administrator).

Starts the simulators, starts the raw-socket capture on all interfaces, sends
real traffic via loopback AND via this PC's LAN IP, writes the result to the
file given as argv[1]."""
import os
import sys
import time
import traceback

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

out = open(sys.argv[1] if len(sys.argv) > 1 else "live_result.txt", "w")


def p(*a):
    print(*a, file=out, flush=True)


try:
    from simulators import start
    from modality_tester import net_tools as nt
    from modality_tester.monitor import ALL_INTERFACES, RawCaptureMonitor, local_ips

    servers = start(51112, 51113, block=False, host="0.0.0.0")
    events = []
    pacs = RawCaptureMonitor(ALL_INTERFACES, 51112, "", events.append)
    mwl = RawCaptureMonitor(ALL_INTERFACES, 51113, "", events.append)
    pacs.start()
    mwl.start()
    time.sleep(0.5)
    lan = local_ips()[0]
    for host in ("127.0.0.1", lan):
        p(host, nt.c_echo(host, 51112, "SIM_PACS", "CT01"))
        p(host, nt.send_test_image(host, 51112, "SIM_PACS", "CT01")[0])
        ok, msg, items = nt.mwl_query(host, 51113, "SIM_MWL", "CT01", nt.build_mwl_query())
        p(host, msg)
    time.sleep(2)
    pacs.stop()
    mwl.stop()
    for e in events:
        if e["type"] == "dimse":
            ds = e["ds"]
            p(f"  {e['conn']} {e['client']:>22} {e['command']:12} {e['calling']}->{e['called']}"
              f" status={e['status']} PN={ds.get('PatientName', '') if ds is not None else ''}")
        elif e["type"] in ("monitor", "warning", "assoc_rq", "conn_open"):
            p(f"  {e.get('conn', '')} {e['type']} {e.get('client', '')} {e.get('text', '')}")
    cmds = [e["command"] for e in events if e["type"] == "dimse"]
    p("COUNTS", {c: cmds.count(c) for c in sorted(set(cmds))})
    for s in servers:
        s.shutdown()
    p("DONE")
except Exception:
    p(traceback.format_exc())
out.close()
