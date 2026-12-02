"""LIVE regression test (run as Administrator) for the reported bug:
PACS on 127.0.0.1, capture interface set to the LAN IP -> nothing captured.
With the fix the GUI adds the loopback interface for a 127.0.0.1 target."""
import os
import sys
import time
import traceback

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
out = open(sys.argv[1] if len(sys.argv) > 1 else "loopback_result.txt", "w")


def p(*a):
    print(*a, file=out, flush=True)


try:
    from simulators import start
    from modality_tester import net_tools as nt
    from modality_tester.monitor import (RawCaptureMonitor, capture_ip_for_host,
                                         interface_exists, local_ips)

    servers = start(52011, 52012, block=False)
    lan = local_ips()[0]
    p("interface_exists('10.20.30.16') =", interface_exists("10.20.30.16"),
      "| capture_ip_for_host('127.0.0.1') =", capture_ip_for_host("127.0.0.1"))
    for label, extra in (("before fix (LAN only)", []),
                         ("after fix (LAN + target)", [capture_ip_for_host("127.0.0.1")])):
        ev = []
        mon = RawCaptureMonitor(lan, 52011, "", ev.append, extra_ips=extra)
        mon.start()
        time.sleep(0.5)
        nt.c_echo("127.0.0.1", 52011, "SIM_PACS", "VDICOM_STR_SCU")
        nt.send_test_image("127.0.0.1", 52011, "SIM_PACS", "VDICOM_STR_SCU")
        time.sleep(1.5)
        mon.stop()
        cmds = [e["command"] for e in ev if e["type"] == "dimse"]
        p(f"{label}: capture on {mon.ips} -> packets={mon.packets} dimse={cmds}")
    for s in servers:
        s.shutdown()
    p("DONE")
except Exception:
    p(traceback.format_exc())
out.close()
