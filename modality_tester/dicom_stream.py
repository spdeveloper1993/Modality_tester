"""Passive DICOM Upper Layer (PS3.8) stream decoder.

Feeds raw TCP bytes of one DICOM connection (both directions) and emits
high level events: association request/accept/reject, release, abort and
fully re-assembled DIMSE messages (command set + decoded data set header).

The decoder never writes to the network - it is used both by the relay
(proxy) monitor and by the passive packet-capture monitor.
"""
from __future__ import annotations

import io
import re
import struct
import threading
import time
import zlib
from typing import Callable, Optional

from pydicom.dataset import Dataset
from pydicom.filereader import data_element_generator

IMPLICIT_LE = "1.2.840.10008.1.2"
EXPLICIT_LE = "1.2.840.10008.1.2.1"
DEFLATED_LE = "1.2.840.10008.1.2.1.99"
EXPLICIT_BE = "1.2.840.10008.1.2.2"

C2S = "c2s"  # modality (SCU) -> server (PACS / worklist SCP)
S2C = "s2c"  # server -> modality

PDU_NAMES = {
    0x01: "A-ASSOCIATE-RQ",
    0x02: "A-ASSOCIATE-AC",
    0x03: "A-ASSOCIATE-RJ",
    0x04: "P-DATA-TF",
    0x05: "A-RELEASE-RQ",
    0x06: "A-RELEASE-RP",
    0x07: "A-ABORT",
}

COMMAND_NAMES = {
    0x0001: "C-STORE-RQ", 0x8001: "C-STORE-RSP",
    0x0010: "C-GET-RQ", 0x8010: "C-GET-RSP",
    0x0020: "C-FIND-RQ", 0x8020: "C-FIND-RSP",
    0x0021: "C-MOVE-RQ", 0x8021: "C-MOVE-RSP",
    0x0030: "C-ECHO-RQ", 0x8030: "C-ECHO-RSP",
    0x0FFF: "C-CANCEL-RQ",
    0x0100: "N-EVENT-REPORT-RQ", 0x8100: "N-EVENT-REPORT-RSP",
    0x0110: "N-GET-RQ", 0x8110: "N-GET-RSP",
    0x0120: "N-SET-RQ", 0x8120: "N-SET-RSP",
    0x0130: "N-ACTION-RQ", 0x8130: "N-ACTION-RSP",
    0x0140: "N-CREATE-RQ", 0x8140: "N-CREATE-RSP",
    0x0150: "N-DELETE-RQ", 0x8150: "N-DELETE-RSP",
}

# A-ASSOCIATE-RJ (result, source, reason) descriptions
RJ_RESULT = {1: "rejected-permanent", 2: "rejected-transient"}
RJ_SOURCE = {1: "service-user", 2: "service-provider (ACSE)", 3: "service-provider (presentation)"}
RJ_REASON = {
    1: {1: "no-reason-given", 2: "application-context-name-not-supported",
        3: "calling-AE-title-not-recognized", 7: "called-AE-title-not-recognized"},
    2: {1: "no-reason-given", 2: "protocol-version-not-supported"},
    3: {1: "temporary-congestion", 2: "local-limit-exceeded"},
}
PC_RESULT = {0: "accepted", 1: "user-rejection", 2: "no-reason (provider rejection)",
             3: "abstract-syntax-not-supported", 4: "transfer-syntaxes-not-supported"}
ABORT_SOURCE = {0: "service-user", 1: "reserved", 2: "service-provider"}
ABORT_REASON = {0: "not-specified", 1: "unrecognized-PDU", 2: "unexpected-PDU",
                4: "unrecognized-PDU-parameter", 5: "unexpected-PDU-parameter",
                6: "invalid-PDU-parameter-value"}

# Keep at most this many bytes of each data set (enough for the header;
# pixel data is ignored for monitoring purposes).
MAX_DATASET_KEEP = 4 * 1024 * 1024
MAX_PDU_LENGTH = 512 * 1024 * 1024


_PDU_CANDIDATE = re.compile(rb"[\x04-\x07]\x00")
_SMALL_PDU = {5: b"\x00\x00\x00\x04\x00\x00\x00\x00", 6: b"\x00\x00\x00\x04\x00\x00\x00\x00"}


def find_pdu_start(buf, start: int) -> int:
    """Find a position in *buf* that very likely starts a PDU (used to resync
    after a capture started mid-association or dropped packets).

    Returns -1 if none found (caller keeps the last 11 bytes and retries)."""
    n = len(buf)
    for m in _PDU_CANDIDATE.finditer(buf, start):
        i = m.start()
        if i + 12 > n:
            return -1
        t = buf[i]
        if t == 4:
            length = struct.unpack_from(">I", buf, i + 2)[0]
            item_len = struct.unpack_from(">I", buf, i + 6)[0]
            ctx_id, mch = buf[i + 10], buf[i + 11]
            if 6 <= length <= 64 * 1024 * 1024 and ctx_id & 1 and mch <= 3 and \
                    2 <= item_len <= length - 4:
                # one PDV per PDU (usual), or a valid second PDV header follows
                if item_len == length - 4:
                    return i
                j = i + 6 + 4 + item_len
                if j + 6 <= i + 6 + length and j + 6 <= n:
                    l2 = struct.unpack_from(">I", buf, j)[0]
                    if buf[j + 4] == ctx_id and buf[j + 5] <= 3 and \
                            l2 == i + 6 + length - j - 4:
                        return i
        elif t in _SMALL_PDU:
            if bytes(buf[i + 2:i + 10]) == _SMALL_PDU[t]:
                return i
        elif t == 7:
            if bytes(buf[i + 2:i + 8]) == b"\x00\x00\x00\x04\x00\x00" and buf[i + 8] <= 2:
                return i
    return -1


def _uid(raw: bytes) -> str:
    return raw.decode("ascii", "replace").rstrip("\x00 ").strip()


def _ae(raw: bytes) -> str:
    return raw.decode("ascii", "replace").strip().strip("\x00")


def status_text(status: Optional[int]) -> str:
    if status is None:
        return ""
    if status == 0x0000:
        return "Success"
    if status in (0xFF00, 0xFF01):
        return "Pending"
    if status == 0xFE00:
        return "Cancelled"
    if status in (0x0001, 0x0107, 0x0116) or (status & 0xF000) == 0xB000:
        return f"Warning (0x{status:04X})"
    named = {
        0x0110: "Processing failure", 0x0111: "Duplicate SOP instance",
        0x0112: "No such SOP instance", 0x0117: "Invalid object instance",
        0x0118: "No such SOP class", 0x0122: "SOP class not supported",
        0x0124: "Refused: not authorized", 0x0211: "Unrecognized operation",
        0xA700: "Refused: out of resources", 0xA701: "Refused: out of resources",
        0xA702: "Refused: out of resources", 0xA801: "Move destination unknown",
        0xA900: "Data set does not match SOP class",
        0xC000: "Error: cannot understand",
    }
    if status in named:
        return f"Failed - {named[status]} (0x{status:04X})"
    if (status & 0xF000) in (0xA000, 0xC000):
        return f"Failed (0x{status:04X})"
    return f"Status 0x{status:04X}"


def status_category(status: Optional[int]) -> str:
    """Return one of success / pending / warning / failure / unknown."""
    if status is None:
        return "unknown"
    if status == 0x0000:
        return "success"
    if status in (0xFF00, 0xFF01):
        return "pending"
    if status in (0x0001, 0x0107, 0x0116) or (status & 0xF000) == 0xB000:
        return "warning"
    return "failure"


def decode_dataset(raw: bytes, ts: Optional[str], stop_at_pixels: bool = True) -> Dataset:
    """Decode (possibly truncated) raw data set bytes into a pydicom Dataset.

    Decoding is tolerant: everything that could be parsed before a
    truncation / error is returned.
    """
    if ts == DEFLATED_LE:
        try:
            raw = zlib.decompressobj(-zlib.MAX_WBITS).decompress(raw)
        except zlib.error:
            pass
        ts = EXPLICIT_LE
    implicit = ts == IMPLICIT_LE
    little = ts != EXPLICIT_BE

    def _try(implicit_vr: bool) -> Dataset:
        elems = {}
        stop = (lambda tag, vr, length: tag >= 0x7FE00010) if stop_at_pixels else None
        fp = io.BytesIO(raw)
        try:
            for elem in data_element_generator(fp, implicit_vr, little, stop_when=stop,
                                               defer_size=None):
                elems[elem.tag] = elem
        except Exception:  # truncated or malformed: keep what we have
            pass
        ds = Dataset(elems)
        try:
            ds.set_original_encoding(implicit_vr, little, None)
        except Exception:
            pass
        return ds

    ds = _try(implicit)
    if ts is None and len(ds) == 0:  # unknown TS (capture started mid-association)
        ds = _try(not implicit)
    return ds


def _get(ds: Dataset, tag: int, default=None):
    try:
        elem = ds.get(tag)
        if elem is None:
            return default
        return elem.value
    except Exception:
        return default


class _PendingMessage:
    __slots__ = ("cmd", "data", "data_len", "cmd_ds", "started")

    def __init__(self):
        self.cmd = bytearray()
        self.data = bytearray()
        self.data_len = 0
        self.cmd_ds: Optional[Dataset] = None
        self.started = time.time()


class DicomConnection:
    """Decodes a single DICOM association from both directions of a TCP stream."""

    def __init__(self, conn_id: str, client: str, server: str,
                 emit: Callable[[dict], None], midstream: bool = False):
        self.conn_id = conn_id
        self.client = client
        self.server = server
        self.emit = emit
        self.calling_ae = ""
        self.called_ae = ""
        self.contexts: dict[int, dict] = {}
        self.max_pdu = {C2S: None, S2C: None}
        self.impl = {C2S: "", S2C: ""}
        self._buf = {C2S: bytearray(), S2C: bytearray()}
        self._pending: dict[str, dict[int, _PendingMessage]] = {C2S: {}, S2C: {}}
        self._lock = threading.Lock()
        self._desynced = {C2S: False, S2C: False}
        # Capture joined an existing connection: find a PDU boundary first.
        self._needs_sync = {C2S: midstream, S2C: midstream}
        self.bytes = {C2S: 0, S2C: 0}
        if midstream:
            self._event("warning", direction=C2S,
                        text="Capture joined an association already in progress - "
                             "decoding starts at the next DICOM message (AE titles may "
                             "be unknown for this connection)")

    # ------------------------------------------------------------------ helpers
    def _event(self, etype: str, **kw) -> None:
        ev = {"type": etype, "conn": self.conn_id, "client": self.client,
              "server": self.server, "calling": self.calling_ae,
              "called": self.called_ae, "time": time.time()}
        ev.update(kw)
        try:
            self.emit(ev)
        except Exception:
            pass

    # ------------------------------------------------------------------ input
    def feed(self, direction: str, data: bytes) -> None:
        if not data:
            return
        with self._lock:
            self.bytes[direction] += len(data)
            buf = self._buf[direction]
            buf.extend(data)
            pos = 0
            n = len(buf)
            while n - pos >= 6:
                if self._needs_sync[direction]:
                    p = find_pdu_start(buf, pos)
                    if p < 0:
                        pos = max(pos, n - 11)
                        break
                    pos = p
                    self._needs_sync[direction] = False
                    if n - pos < 6:
                        break
                pdu_type = buf[pos]
                length = struct.unpack_from(">I", buf, pos + 2)[0]
                if pdu_type not in PDU_NAMES or length > MAX_PDU_LENGTH or buf[pos + 1] != 0:
                    if not self._desynced[direction]:
                        self._desynced[direction] = True
                        self._event("warning", direction=direction,
                                    text="Stream not aligned on a DICOM PDU (lost packets or "
                                         "non-DICOM traffic) - resynchronising")
                    self._pending[direction].clear()
                    self._needs_sync[direction] = True
                    pos += 1
                    continue
                if n - pos < 6 + length:
                    break
                body = bytes(buf[pos + 6:pos + 6 + length])
                pos += 6 + length
                self._desynced[direction] = False
                try:
                    self._handle_pdu(direction, pdu_type, body)
                except Exception as exc:  # never let a decoding issue break monitoring
                    self._event("warning", direction=direction,
                                text=f"Failed to decode {PDU_NAMES.get(pdu_type)}: {exc}")
            if pos:
                del buf[:pos]

    def resync(self, direction: str, lost: int) -> None:
        """Called when the capture lost *lost* bytes of this direction."""
        with self._lock:
            self._buf[direction].clear()
            self._pending[direction].clear()
            self._needs_sync[direction] = True
        self._event("warning", direction=direction,
                    text=f"{lost} bytes not captured (packets dropped) - the DICOM message "
                         f"in transit could not be decoded; resynchronising")

    def close(self, reason: str = "") -> None:
        self._event("conn_close", reason=reason, bytes_c2s=self.bytes[C2S],
                    bytes_s2c=self.bytes[S2C])

    # ------------------------------------------------------------------ PDUs
    def _handle_pdu(self, direction: str, pdu_type: int, body: bytes) -> None:
        if pdu_type == 0x01:
            self._handle_assoc_rq(direction, body)
        elif pdu_type == 0x02:
            self._handle_assoc_ac(direction, body)
        elif pdu_type == 0x03:
            result, source, reason = body[1], body[2], body[3]
            reason_txt = RJ_REASON.get(source, {}).get(reason, f"reason {reason}")
            self._event("assoc_rj", direction=direction,
                        result=RJ_RESULT.get(result, str(result)),
                        source=RJ_SOURCE.get(source, str(source)), reason=reason_txt)
        elif pdu_type == 0x04:
            self._handle_pdata(direction, body)
        elif pdu_type == 0x05:
            self._event("release_rq", direction=direction)
        elif pdu_type == 0x06:
            self._event("release_rp", direction=direction)
        elif pdu_type == 0x07:
            source, reason = body[2], body[3]
            self._event("abort", direction=direction,
                        source=ABORT_SOURCE.get(source, str(source)),
                        reason=ABORT_REASON.get(reason, str(reason)))

    def _iter_items(self, data: bytes, pos: int):
        while pos + 4 <= len(data):
            itype = data[pos]
            ilen = struct.unpack_from(">H", data, pos + 2)[0]
            yield itype, data[pos + 4:pos + 4 + ilen]
            pos += 4 + ilen

    def _parse_user_info(self, direction: str, item: bytes) -> None:
        for stype, sub in self._iter_items(item, 0):
            if stype == 0x51 and len(sub) >= 4:
                self.max_pdu[direction] = struct.unpack(">I", sub[:4])[0]
            elif stype == 0x52:
                self.impl[direction] = _uid(sub) + self.impl[direction]
            elif stype == 0x55:
                self.impl[direction] = (self.impl[direction] + " " + _ae(sub)).strip()

    def _handle_assoc_rq(self, direction: str, body: bytes) -> None:
        self.called_ae = _ae(body[4:20])
        self.calling_ae = _ae(body[20:36])
        self.contexts.clear()
        for itype, item in self._iter_items(body, 68):
            if itype == 0x20:
                ctx_id = item[0]
                abstract, ts_list = "", []
                for stype, sub in self._iter_items(item, 4):
                    if stype == 0x30:
                        abstract = _uid(sub)
                    elif stype == 0x40:
                        ts_list.append(_uid(sub))
                self.contexts[ctx_id] = {"abstract": abstract, "proposed": ts_list,
                                         "ts": None, "result": None}
            elif itype == 0x50:
                self._parse_user_info(direction, item)
        self._event("assoc_rq", direction=direction,
                    contexts={k: dict(v) for k, v in self.contexts.items()},
                    max_pdu=self.max_pdu[direction], implementation=self.impl[direction])

    def _handle_assoc_ac(self, direction: str, body: bytes) -> None:
        for itype, item in self._iter_items(body, 68):
            if itype == 0x21:
                ctx_id, result = item[0], item[2]
                ts = None
                for stype, sub in self._iter_items(item, 4):
                    if stype == 0x40:
                        ts = _uid(sub)
                ctx = self.contexts.setdefault(ctx_id, {"abstract": "", "proposed": [],
                                                        "ts": None, "result": None})
                ctx["result"] = PC_RESULT.get(result, str(result))
                ctx["ts"] = ts if result == 0 else None
            elif itype == 0x50:
                self._parse_user_info(direction, item)
        accepted = [c for c in self.contexts.values() if c["result"] == "accepted"]
        self._event("assoc_ac", direction=direction,
                    contexts={k: dict(v) for k, v in self.contexts.items()},
                    accepted=len(accepted), max_pdu=self.max_pdu[direction],
                    implementation=self.impl[direction])

    def _handle_pdata(self, direction: str, body: bytes) -> None:
        pos = 0
        pend = self._pending[direction]
        while pos + 6 <= len(body):
            item_len = struct.unpack_from(">I", body, pos)[0]
            ctx_id = body[pos + 4]
            mch = body[pos + 5]
            frag = body[pos + 6:pos + 4 + item_len]
            pos += 4 + item_len
            is_cmd = bool(mch & 0x01)
            is_last = bool(mch & 0x02)
            msg = pend.get(ctx_id)
            if msg is None:
                msg = pend[ctx_id] = _PendingMessage()
            if is_cmd:
                msg.cmd.extend(frag)
                if is_last:
                    msg.cmd_ds = decode_dataset(bytes(msg.cmd), IMPLICIT_LE)
                    if _get(msg.cmd_ds, 0x00000800, 0x0101) == 0x0101:
                        del pend[ctx_id]
                        self._emit_dimse(direction, ctx_id, msg)
            else:
                msg.data_len += len(frag)
                if len(msg.data) < MAX_DATASET_KEEP:
                    msg.data.extend(frag[:MAX_DATASET_KEEP - len(msg.data)])
                if is_last:
                    del pend[ctx_id]
                    self._emit_dimse(direction, ctx_id, msg)

    def _emit_dimse(self, direction: str, ctx_id: int, msg: _PendingMessage) -> None:
        if msg.cmd_ds is None:  # data set tail without its command (resync) - skip
            return
        cmd = msg.cmd_ds
        field = _get(cmd, 0x00000100)
        if field not in COMMAND_NAMES:
            return
        ctx = self.contexts.get(ctx_id, {})
        ds = None
        if msg.data_len:
            ds = decode_dataset(bytes(msg.data), ctx.get("ts"))
        status = _get(cmd, 0x00000900)
        self._event(
            "dimse", direction=direction, ctx_id=ctx_id,
            command=COMMAND_NAMES.get(field, f"0x{field:04X}" if field is not None else "?"),
            command_field=field,
            msg_id=_get(cmd, 0x00000110),
            msg_id_rsp=_get(cmd, 0x00000120),
            status=status,
            sop_class=str(_get(cmd, 0x00000002, "") or _get(cmd, 0x00000003, "") or
                          ctx.get("abstract", "")),
            sop_instance=str(_get(cmd, 0x00001000, "") or _get(cmd, 0x00001001, "")),
            move_originator=str(_get(cmd, 0x00001030, "") or ""),
            transfer_syntax=ctx.get("ts"),
            cmd_ds=cmd, ds=ds, ds_size=msg.data_len,
            duration=time.time() - msg.started,
        )
