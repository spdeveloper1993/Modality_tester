"""Replay recorded DICOM traffic as raw IPv4 packets through the passive-capture
parser (same code path as the live Windows raw-socket capture, no admin needed).

Scenarios: fragmented + reordered + duplicated segments, a dropped packet in
the middle of an image, and capture joining mid-association."""
import os
import random
import socket
import struct
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from pydicom.uid import ExplicitVRLittleEndian  # noqa: E402
from pynetdicom import AE  # noqa: E402
from pynetdicom.sop_class import SecondaryCaptureImageStorage  # noqa: E402

from simulators import start  # noqa: E402
from modality_tester import net_tools as nt  # noqa: E402
from modality_tester.monitor import _FlowTracker  # noqa: E402

random.seed(7)
servers = start(31112, 31113, block=False)
recordings = []  # one list of (direction, bytes) per TCP connection


def recording_relay(listen, target):
    ls = socket.socket()
    ls.bind(("127.0.0.1", listen))
    ls.listen(5)

    def serve():
        while True:
            c, _ = ls.accept()
            rec = []
            recordings.append(rec)
            u = socket.create_connection(("127.0.0.1", target))

            def pump(a, b, d):
                while True:
                    x = a.recv(65536)
                    if not x:
                        b.shutdown(socket.SHUT_WR)
                        break
                    rec.append((d, x))
                    b.sendall(x)
            t = threading.Thread(target=pump, args=(u, c, "s2c"), daemon=True)
            t.start()
            pump(c, u, "c2s")
            t.join()
    threading.Thread(target=serve, daemon=True).start()


recording_relay(32113, 31113)
recording_relay(32112, 31112)
time.sleep(0.2)

# connection 0: worklist query
print(nt.mwl_query("127.0.0.1", 32113, "SIM_MWL", "MR01", nt.build_mwl_query())[1])
time.sleep(0.3)
# connection 1: five 256x256 images in ONE association (explicit VR)
ae = AE(ae_title="CT01")
ae.add_requested_context(SecondaryCaptureImageStorage, ExplicitVRLittleEndian)
assoc = ae.associate("127.0.0.1", 32112, ae_title="SIM_PACS")
assert assoc.is_established
for i in range(5):
    ds = nt.make_test_image("CT01")
    ds.Rows = ds.Columns = 256
    ds.PixelData = os.urandom(256 * 256)  # random bytes: worst case for false resync
    ds.InstanceNumber = i + 1
    assert assoc.send_c_store(ds).Status == 0
assoc.release()
time.sleep(0.5)


def ip_tcp(src, dst, sport, dport, seq, flags, payload=b""):
    tcp = struct.pack(">HHIIBBHHH", sport, dport, seq, 0, 5 << 4, flags, 65535, 0, 0)
    total = 20 + len(tcp) + len(payload)
    ip = struct.pack(">BBHHHBBH4s4s", 0x45, 0, total, 1, 0x4000, 128, 6, 0,
                     socket.inet_aton(src), socket.inet_aton(dst))
    return ip + tcp + payload


def packets(rec, cli_port, mss=1460, shuffle=True, drop_at=None):
    cli, srv = ("10.0.0.5", cli_port), ("10.0.0.9", 104)
    seq = {"c2s": 1000, "s2c": 9000}
    pk = [ip_tcp(cli[0], srv[0], cli[1], srv[1], 999, 0x02),
          ip_tcp(srv[0], cli[0], srv[1], cli[1], 8999, 0x12)]
    for d, data in rec:
        segs, pos = [], 0
        while pos < len(data):
            n = random.randint(1, mss)
            segs.append((seq[d] + pos, data[pos:pos + n]))
            pos += n
        seq[d] += len(data)
        if shuffle and len(segs) > 3:
            segs[1], segs[2] = segs[2], segs[1]
            segs.append(segs[0])
        for s, chunk in segs:
            a, b = (cli, srv) if d == "c2s" else (srv, cli)
            pk.append(ip_tcp(a[0], b[0], a[1], b[1], s, 0x18, chunk))
    pk.append(ip_tcp(cli[0], srv[0], cli[1], srv[1], seq["c2s"], 0x11))
    pk.append(ip_tcp(srv[0], cli[0], srv[1], cli[1], seq["s2c"], 0x11))
    # trailing ACKs after FIN must not open a phantom connection
    pk.append(ip_tcp(cli[0], srv[0], cli[1], srv[1], seq["c2s"] + 1, 0x10))
    pk.append(ip_tcp(srv[0], cli[0], srv[1], cli[1], seq["s2c"] + 1, 0x10))
    if drop_at is not None:
        del pk[drop_at]
    return pk


def run(pk):
    ev = []
    tr = _FlowTracker(104, "10.0.0.9", ev.append)
    for p in pk:
        tr.on_ipv4(p)
    return ev


def summary(ev):
    return [e["command"] if e["type"] == "dimse" else e["type"] for e in ev]


# --- 1. worklist, fragmented / reordered / duplicated
ev = run(packets(recordings[0], 50000, mss=40))
items = [e["ds"] for e in ev if e["type"] == "dimse" and e["command"] == "C-FIND-RSP"
         and e["ds"] is not None]
print("1:", summary(ev))
assert [str(i.PatientName) for i in items] == ["DOE^JOHN", "SMITH^JANE"]
assert ev[-1]["type"] == "conn_close"

# --- 2. five images, normal
ev = run(packets(recordings[1], 50001))
s = summary(ev)
print("2:", s.count("C-STORE-RQ"), "stores,", s.count("C-STORE-RSP"), "responses")
assert s.count("C-STORE-RQ") == 5 and s.count("C-STORE-RSP") == 5
assert s.count("conn_open") == 1 and "warning" not in s, s
st = [e for e in ev if e.get("command") == "C-STORE-RQ"]
assert [int(e["ds"].InstanceNumber) for e in st] == [1, 2, 3, 4, 5]
assert st[0]["transfer_syntax"] == ExplicitVRLittleEndian

# --- 3. drop a packet in the middle of image 2
pk = packets(recordings[1], 50002, shuffle=False)
c2s_data = [i for i, p in enumerate(pk) if struct.unpack_from(">H", p, 22)[0] == 104
            and len(p) > 40]
ev = run(packets(recordings[1], 50002, shuffle=False,
                 drop_at=c2s_data[len(c2s_data) * 3 // 10]))
s = summary(ev)
print("3:", s.count("C-STORE-RQ"), "stores,", s.count("C-STORE-RSP"), "responses, warnings:",
      [e["text"][:60] for e in ev if e["type"] == "warning"])
assert s.count("C-STORE-RQ") == 4 and s.count("C-STORE-RSP") == 5

# --- 4. capture joins mid-association (skip the first 40% of packets)
pk = packets(recordings[1], 50003, shuffle=False)
ev = run(pk[len(pk) * 4 // 10:])
s = summary(ev)
st = [int(e["ds"].InstanceNumber) for e in ev if e.get("command") == "C-STORE-RQ"]
print("4: instances decoded after joining mid-stream:", st, "| responses",
      s.count("C-STORE-RSP"))
assert st and st[-1] == 5 and len(st) >= 2
assert all(e["ds"].PatientName == "TEST^CONNECTIVITY" for e in ev
           if e.get("command") == "C-STORE-RQ")

for srv in servers:
    srv.shutdown()
print("CAPTURE DECODE OK")

