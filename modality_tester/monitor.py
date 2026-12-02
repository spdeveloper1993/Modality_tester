"""Port mirroring monitors.

* RawCaptureMonitor - PASSIVE capture of the PACS / worklist DICOM port using
  the raw-socket capture built into Windows (SIO_RCVALL). Nothing has to be
  installed (no Npcap / WinPcap driver) - it only needs Administrator rights.
  Run it on the PACS / worklist server itself (or on the modality's Windows
  console): it sees every packet sent to / from that PC, including loopback.
  The traffic is never touched and the modality needs no re-configuration.

* RelayMonitor - alternative: transparent DICOM relay. The tool listens on a
  port, forwards every byte unchanged to the real server and decodes what it
  sees. The modality is pointed at the tool's IP.
"""
from __future__ import annotations

import ctypes
import itertools
import socket
import struct
import sys
import threading
import time
from typing import Callable, Optional

from .dicom_stream import C2S, S2C, DicomConnection

Emit = Callable[[dict], None]
_conn_counter = itertools.count(1)


def _status(emit: Emit, text: str, level: str = "info") -> None:
    emit({"type": "monitor", "level": level, "text": text, "time": time.time()})


def is_admin() -> bool:
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def local_ips() -> list[str]:
    ips = set()
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ips.add(info[4][0])
    except OSError:
        pass
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("10.255.255.255", 1))
        ips.add(s.getsockname()[0])
        s.close()
    except OSError:
        pass
    ips.discard("127.0.0.1")
    return sorted(ips) or ["127.0.0.1"]


ALL_INTERFACES = "All interfaces"
LOOPBACK_LABEL = "127.0.0.1 (loopback - same-PC traffic)"


def capture_interfaces() -> list[str]:
    return [ALL_INTERFACES] + local_ips() + [LOOPBACK_LABEL]


def interface_ips(label: str) -> list[str]:
    label = (label or "").strip()
    if not label or label == ALL_INTERFACES:
        return local_ips() + ["127.0.0.1"]
    return [label.split()[0]]


def interface_exists(label: str) -> bool:
    label = (label or "").strip()
    if not label or label == ALL_INTERFACES:
        return True
    ip = label.split()[0]
    return ip.startswith("127.") or ip in local_ips()


def capture_ip_for_host(host: str) -> str | None:
    """IP of THIS PC that carries traffic to *host* (loopback for 127.x / own IP),
    or None if *host* is another machine."""
    host = (host or "").strip()
    if not host:
        return None
    try:
        ip = socket.gethostbyname(host)
    except OSError:
        return None
    if ip.startswith("127.") or host.lower() == "localhost":
        return "127.0.0.1"
    if ip in local_ips():
        return ip
    return None


# ============================================================================ relay
class RelayMonitor:
    def __init__(self, listen_host: str, listen_port: int, target_host: str,
                 target_port: int, emit: Emit, connect_timeout: float = 10.0):
        self.listen_host = listen_host or "0.0.0.0"
        self.listen_port = int(listen_port)
        self.target_host = target_host
        self.target_port = int(target_port)
        self.emit = emit
        self.connect_timeout = connect_timeout
        self._sock: Optional[socket.socket] = None
        self._running = False
        self._active: set[socket.socket] = set()
        self._lock = threading.Lock()

    def start(self) -> None:
        if not self.target_host:
            raise ValueError("Target server host is empty")
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            s.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        try:
            s.bind((self.listen_host, self.listen_port))
        except OSError as exc:
            s.close()
            raise OSError(
                f"Cannot listen on port {self.listen_port}: {exc}. If the PACS/worklist "
                f"service runs on this same PC the port is already taken - use Passive "
                f"capture instead.") from exc
        s.listen(32)
        self._sock = s
        self._running = True
        threading.Thread(target=self._accept_loop, daemon=True, name="relay-accept").start()
        _status(self.emit, f"Relay listening on {self.listen_host}:{self.listen_port} -> "
                           f"forwarding to {self.target_host}:{self.target_port}")

    def stop(self) -> None:
        self._running = False
        if self._sock:
            try:
                self._sock.close()
            except OSError:
                pass
        with self._lock:
            for s in list(self._active):
                try:
                    s.close()
                except OSError:
                    pass
            self._active.clear()
        _status(self.emit, "Relay stopped")

    def _accept_loop(self) -> None:
        while self._running:
            try:
                client, addr = self._sock.accept()
            except OSError:
                break
            threading.Thread(target=self._handle, args=(client, addr), daemon=True).start()

    def _handle(self, client: socket.socket, addr) -> None:
        client_txt = f"{addr[0]}:{addr[1]}"
        server_txt = f"{self.target_host}:{self.target_port}"
        conn_id = f"R{next(_conn_counter)}"
        self.emit({"type": "conn_open", "conn": conn_id, "client": client_txt,
                   "server": server_txt, "time": time.time()})
        try:
            upstream = socket.create_connection((self.target_host, self.target_port),
                                                timeout=self.connect_timeout)
            upstream.settimeout(None)
        except OSError as exc:
            self.emit({"type": "conn_error", "conn": conn_id, "client": client_txt,
                       "server": server_txt, "time": time.time(),
                       "text": f"Relay could not connect to real server {server_txt}: {exc}"})
            client.close()
            return
        for s in (client, upstream):
            s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        with self._lock:
            self._active.update((client, upstream))
        dc = DicomConnection(conn_id, client_txt, server_txt, self.emit)
        done = threading.Event()
        remaining = [2]
        rlock = threading.Lock()

        def pump(src: socket.socket, dst: socket.socket, direction: str) -> None:
            try:
                while True:
                    data = src.recv(65536)
                    if not data:
                        break
                    dst.sendall(data)
                    try:
                        dc.feed(direction, data)
                    except Exception:
                        pass
            except OSError:
                pass
            finally:
                try:
                    dst.shutdown(socket.SHUT_WR)
                except OSError:
                    pass
                with rlock:
                    remaining[0] -= 1
                    if remaining[0] == 0:
                        done.set()

        threading.Thread(target=pump, args=(upstream, client, S2C), daemon=True).start()
        pump(client, upstream, C2S)
        done.wait(30)
        for s in (client, upstream):
            try:
                s.close()
            except OSError:
                pass
            with self._lock:
                self._active.discard(s)
        dc.close("connection closed")


# ============================================================================ capture
class _TcpStream:
    """In-order TCP reassembly for one direction, with gap skipping when the
    capture dropped packets (so monitoring never stalls)."""
    MASK = 0xFFFFFFFF
    MAX_OOO_BYTES = 8 * 1024 * 1024
    GAP_TIMEOUT = 1.5  # s - a real retransmission would have arrived by now

    def __init__(self):
        self.next_seq: Optional[int] = None
        self.ooo: dict[int, bytes] = {}
        self.ooo_bytes = 0
        self.gap_since: Optional[float] = None

    def syn(self, seq: int) -> None:
        if self.next_seq is None:  # ignore duplicate SYNs seen on 2 interfaces
            self.next_seq = (seq + 1) & self.MASK

    def _dist(self, seq: int) -> int:
        d = (seq - self.next_seq) & self.MASK
        return d - 0x100000000 if d >= 0x80000000 else d

    def _skip_gap(self) -> int:
        nearest = min(self.ooo, key=self._dist)
        lost = self._dist(nearest)
        self.next_seq = nearest
        return max(lost, 0)

    def flush(self) -> list[tuple[int, bytes]]:
        """Deliver everything still buffered, skipping gaps: [(lost, data)]."""
        parts = []
        while self.ooo:
            lost = self._skip_gap()
            out = bytearray()
            self._drain(out)
            parts.append((lost, bytes(out)))
        self.gap_since = None
        return parts

    def add(self, seq: int, data: bytes, now: Optional[float] = None) -> tuple[bytes, int]:
        """Return (in-order bytes now available, bytes lost in a skipped gap)."""
        if not data:
            return b"", 0
        now = time.time() if now is None else now
        if self.next_seq is None:
            self.next_seq = seq
        diff = self._dist(seq)
        if diff < 0:  # retransmission / duplicate / overlap
            if -diff >= len(data):
                return b"", 0
            data = data[-diff:]
            seq = self.next_seq
            diff = 0
        lost = 0
        if diff > 0:
            if seq not in self.ooo:
                self.ooo[seq] = data
                self.ooo_bytes += len(data)
            if self.gap_since is None:
                self.gap_since = now
            if self.ooo_bytes <= self.MAX_OOO_BYTES and \
                    now - self.gap_since < self.GAP_TIMEOUT:
                return b"", 0
            # The missing segment never came (dropped by capture): skip the gap.
            lost = self._skip_gap()
        out = bytearray()
        if diff == 0:
            out.extend(data)
            self.next_seq = (self.next_seq + len(data)) & self.MASK
        self._drain(out)
        self.gap_since = now if self.ooo else None
        return bytes(out), lost

    def _drain(self, out: bytearray) -> None:
        while True:
            # drain anything now contiguous (also trims overlapping segments)
            progressed = False
            for s in list(self.ooo):
                d = self._dist(s)
                if d <= 0:
                    seg = self.ooo.pop(s)
                    self.ooo_bytes -= len(seg)
                    if -d < len(seg):
                        out.extend(seg[-d:] if d else seg)
                        self.next_seq = (self.next_seq + len(seg) + d) & self.MASK
                        progressed = True
            if not progressed:
                break


class _FlowTracker:
    """Turns TCP segments of the server port into DicomConnection streams."""

    IDLE_TIMEOUT = 600

    def __init__(self, server_port: int, server_ip: str, emit: Emit, prefix: str = "C"):
        self.server_port = int(server_port)
        self.server_ip = (server_ip or "").strip()
        self.emit = emit
        self.prefix = prefix
        self._flows: dict[tuple, dict] = {}
        self._lock = threading.Lock()
        self._last_sweep = time.time()
        self._closed: dict[tuple, float] = {}
        self.packets = 0

    def on_tcp(self, src: str, sport: int, dst: str, dport: int, seq: int, flags: int,
               payload: bytes) -> None:
        if dport == self.server_port and (not self.server_ip or dst == self.server_ip):
            direction, client, server = C2S, (src, sport), (dst, dport)
        elif sport == self.server_port and (not self.server_ip or src == self.server_ip):
            direction, client, server = S2C, (dst, dport), (src, sport)
        else:
            return
        key = (client, server)
        now = time.time()
        with self._lock:
            self.packets += 1
            flow = self._flows.get(key)
            if flow is not None and flags & 0x02 and not flags & 0x10 and \
                    flow["conn"].bytes[C2S] + flow["conn"].bytes[S2C] > 0:
                # new SYN on a reused port pair whose FIN we never saw
                flow["conn"].close("connection replaced")
                del self._flows[key]
                flow = None
            if flow is None:
                is_syn = flags & 0x02 and not flags & 0x10
                if not is_syn:
                    # bare ACK / FIN / RST, or trailing packets of a connection we
                    # just closed: never open a new flow for those
                    if not payload or flags & 0x05 or \
                            now - self._closed.get(key, 0) < 120:
                        return
                midstream = not (flags & 0x02)
                conn_id = f"{self.prefix}{next(_conn_counter)}"
                ctxt, stxt = f"{client[0]}:{client[1]}", f"{server[0]}:{server[1]}"
                flow = {"conn": DicomConnection(conn_id, ctxt, stxt, self.emit,
                                                midstream=midstream),
                        C2S: _TcpStream(), S2C: _TcpStream(), "fin": set(), "last": now}
                self._flows[key] = flow
                self.emit({"type": "conn_open", "conn": conn_id, "client": ctxt,
                           "server": stxt, "time": now, "midstream": midstream})
            flow["last"] = now
            stream: _TcpStream = flow[direction]
            if flags & 0x02:
                stream.syn(seq)
            elif payload:
                data, lost = stream.add(seq, payload)
                if lost:
                    flow["conn"].resync(direction, lost)
                if data:
                    flow["conn"].feed(direction, data)
            if flags & 0x04:
                self._finish(flow, "TCP reset")
                self._flows.pop(key, None)
                self._closed[key] = now
            elif flags & 0x01:
                flow["fin"].add(direction)
                if len(flow["fin"]) == 2:
                    self._finish(flow, "connection closed")
                    self._flows.pop(key, None)
                    self._closed[key] = now
            if now - self._last_sweep > 30:
                self._last_sweep = now
                self._closed = {k: t for k, t in self._closed.items() if now - t < 120}
                for k, f in list(self._flows.items()):
                    if now - f["last"] > self.IDLE_TIMEOUT:
                        self._finish(f, "idle timeout")
                        del self._flows[k]

    @staticmethod
    def _finish(flow: dict, reason: str) -> None:
        conn = flow["conn"]
        for direction in (C2S, S2C):
            for lost, data in flow[direction].flush():
                if lost:
                    conn.resync(direction, lost)
                conn.feed(direction, data)
        conn.close(reason)

    def close_all(self, reason: str) -> None:
        with self._lock:
            for f in self._flows.values():
                self._finish(f, reason)
            self._flows.clear()

    def on_ipv4(self, pkt: bytes) -> None:
        """Parse a raw IPv4 packet (as delivered by a Windows raw socket)."""
        if len(pkt) < 40 or pkt[0] >> 4 != 4 or pkt[9] != 6:
            return
        ihl = (pkt[0] & 0x0F) * 4
        if struct.unpack_from(">H", pkt, 6)[0] & 0x1FFF:  # non-first IP fragment
            return
        sport, dport, seq = struct.unpack_from(">HHI", pkt, ihl)
        if sport != self.server_port and dport != self.server_port:
            return
        total = struct.unpack_from(">H", pkt, 2)[0]
        if total == 0 or total > len(pkt):  # 0 = large-send-offload packet
            total = len(pkt)
        doff = (pkt[ihl + 12] >> 4) * 4
        flags = pkt[ihl + 13]
        self.on_tcp(socket.inet_ntoa(pkt[12:16]), sport, socket.inet_ntoa(pkt[16:20]),
                    dport, seq, flags, pkt[ihl + doff:total])


def capture_available() -> tuple[bool, str]:
    if sys.platform != "win32":
        return False, "Built-in passive capture is only implemented for Windows."
    if not hasattr(socket, "SIO_RCVALL"):
        return False, "This Python build has no raw socket capture support."
    if not is_admin():
        return False, ("Passive capture needs Administrator rights (Windows rule for "
                       "packet capture). Close the tool and start it with right-click -> "
                       "'Run as administrator'. Nothing needs to be installed.")
    return True, "ok"


class RawCaptureMonitor(_FlowTracker):
    """Driver-less passive capture using Windows raw sockets (SIO_RCVALL)."""

    NO_TRAFFIC_WARN = 20  # s

    def __init__(self, interface_label: str, server_port: int, server_ip: str, emit: Emit,
                 extra_ips: list[str] | None = None):
        super().__init__(server_port, server_ip, emit, prefix="C")
        self.ips = interface_ips(interface_label)
        for ip in extra_ips or []:
            if ip and ip not in self.ips:
                self.ips.append(ip)
        self._socks: list[socket.socket] = []
        self._running = False

    def _watchdog(self) -> None:
        time.sleep(self.NO_TRAFFIC_WARN)
        if self._running and self.packets == 0:
            opened = ", ".join(s.getsockname()[0] for s in self._socks) or "-"
            _status(self.emit,
                    f"No traffic on TCP port {self.server_port} seen yet on {opened}. Check: "
                    f"(1) the DICOM port is the port the server LISTENS on; (2) this PC is "
                    f"the server (driver-less capture only sees this PC's traffic); "
                    f"(3) Interface = All interfaces (127.0.0.1 traffic is on loopback).",
                    "warning")

    def start(self) -> None:
        ok, msg = capture_available()
        if not ok:
            raise PermissionError(msg)
        errors = []
        for ip in self.ips:
            try:
                s = socket.socket(socket.AF_INET, socket.SOCK_RAW, socket.IPPROTO_IP)
                try:
                    s.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 64 * 1024 * 1024)
                except OSError:
                    pass
                s.bind((ip, 0))
                s.setsockopt(socket.IPPROTO_IP, socket.IP_HDRINCL, 1)
                s.ioctl(socket.SIO_RCVALL, socket.RCVALL_ON)
                self._socks.append(s)
            except OSError as exc:
                errors.append(f"{ip}: {exc}")
        if not self._socks:
            raise OSError("Could not open raw capture on any interface: " + "; ".join(errors))
        self._running = True
        for s in self._socks:
            threading.Thread(target=self._reader, args=(s,), daemon=True,
                             name=f"capture-{s.getsockname()[0]}").start()
        opened = ", ".join(s.getsockname()[0] for s in self._socks)
        filt = f"TCP port {self.server_port}" + (f" host {self.server_ip}" if self.server_ip
                                                  else "")
        _status(self.emit, f"Passive capture started on {opened} - filter {filt}")
        for e in errors:
            _status(self.emit, f"Capture not available on {e}", "warning")
        threading.Thread(target=self._watchdog, daemon=True).start()

    def _reader(self, s: socket.socket) -> None:
        recv = s.recv
        while self._running:
            try:
                pkt = recv(65535)
            except OSError:
                break
            try:
                self.on_ipv4(pkt)
            except Exception as exc:
                self.emit({"type": "monitor", "level": "warning", "time": time.time(),
                           "text": f"Packet decode error: {exc}"})

    def stop(self) -> None:
        self._running = False
        for s in self._socks:
            try:
                s.ioctl(socket.SIO_RCVALL, socket.RCVALL_OFF)
            except OSError:
                pass
            try:
                s.close()
            except OSError:
                pass
        self._socks.clear()
        self.close_all("capture stopped")
        _status(self.emit, f"Passive capture stopped ({self.packets} DICOM packets seen)")
