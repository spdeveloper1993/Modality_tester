"""End-to-end test: simulators <- relay mirror <- active test tools."""
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from simulators import start  # noqa: E402
from modality_tester import net_tools as nt  # noqa: E402
from modality_tester.monitor import RelayMonitor  # noqa: E402

events = []
servers = start(21112, 21113, block=False)
pacs_mon = RelayMonitor("127.0.0.1", 22112, "127.0.0.1", 21112, events.append)
mwl_mon = RelayMonitor("127.0.0.1", 22113, "127.0.0.1", 21113, events.append)
pacs_mon.start()
mwl_mon.start()

print(nt.tcp_check("127.0.0.1", 22112))
print(nt.c_echo("127.0.0.1", 22112, "SIM_PACS", "CT01"))
print(nt.send_test_image("127.0.0.1", 22112, "SIM_PACS", "CT01"))
ok, msg, items = nt.mwl_query("127.0.0.1", 22113, "SIM_MWL", "CT01",
                              nt.build_mwl_query(modality="CT"))
print(ok, msg, [str(i.PatientName) for i in items])
print(nt.c_echo("127.0.0.1", 22112, "SIM_PACS", "CT01"))
time.sleep(1)

for ev in events:
    if ev["type"] == "dimse":
        ds = ev["ds"]
        extra = ""
        if ds is not None:
            extra = f" PN={ds.get('PatientName', '')} PID={ds.get('PatientID', '')}"
            try:
                extra += f" SPSmod={ds.ScheduledProcedureStepSequence[0].Modality}"
            except Exception:
                pass
        print(f"  {ev['conn']} {ev['command']:12} id={ev['msg_id']}/{ev['msg_id_rsp']} "
              f"status={ev['status']} {ev['calling']}->{ev['called']} ts={ev['transfer_syntax']}"
              f" size={ev['ds_size']}{extra}")
    else:
        print(f"  {ev.get('conn', '')} {ev['type']} {ev.get('text', '')}")

cmds = [e["command"] for e in events if e["type"] == "dimse"]
assert cmds.count("C-STORE-RQ") == 1 and cmds.count("C-STORE-RSP") == 1, cmds
assert cmds.count("C-FIND-RSP") == 2, cmds  # 1 pending item (CT) + final
assert cmds.count("C-ECHO-RQ") == 2
item = [e for e in events if e["type"] == "dimse" and e["command"] == "C-FIND-RSP"
        and e["ds"] is not None][0]["ds"]
assert str(item.PatientName) == "DOE^JOHN"
assert item.ScheduledProcedureStepSequence[0].Modality == "CT"
pacs_mon.stop()
mwl_mon.stop()
for s in servers:
    s.shutdown()
print("ALL OK")
