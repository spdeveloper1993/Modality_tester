"""Active connectivity tests: ICMP ping, TCP port check, DICOM C-ECHO,
Modality Worklist C-FIND and test-image C-STORE."""
from __future__ import annotations

import datetime as _dt
import logging
import re
import socket
import subprocess
import sys
import time

from pydicom.dataset import Dataset, FileMetaDataset
from pydicom.sequence import Sequence
from pydicom.uid import ExplicitVRLittleEndian, ImplicitVRLittleEndian, generate_uid
from pynetdicom import AE
from pynetdicom.sop_class import (ModalityWorklistInformationFind,
                                  SecondaryCaptureImageStorage, Verification)

from .dicom_stream import status_text

logging.getLogger("pynetdicom").setLevel(logging.CRITICAL)

_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0


def ping(host: str, count: int = 4, timeout_ms: int = 1000) -> tuple[bool, str]:
    if sys.platform == "win32":
        cmd = ["ping", "-n", str(count), "-w", str(timeout_ms), host]
    else:
        cmd = ["ping", "-c", str(count), "-W", str(max(1, timeout_ms // 1000)), host]
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, errors="replace",
                           timeout=count * (timeout_ms / 1000 + 1) + 5,
                           creationflags=_NO_WINDOW)
    except Exception as exc:
        return False, f"Ping failed to run: {exc}"
    out = p.stdout.strip()
    replies = len(re.findall(r"TTL=|ttl=", out))
    ok = replies > 0
    summary = f"{replies}/{count} replies"
    m = re.search(r"Average = (\d+)ms", out) or re.search(r"= [\d.]+/([\d.]+)/", out)
    if m:
        summary += f", avg {m.group(1)} ms"
    return ok, f"Ping {host}: {'OK' if ok else 'FAILED'} ({summary})\n{out}"


def tcp_check(host: str, port: int, timeout: float = 5.0) -> tuple[bool, str]:
    t0 = time.perf_counter()
    try:
        with socket.create_connection((host, int(port)), timeout=timeout):
            ms = (time.perf_counter() - t0) * 1000
        return True, f"TCP port {host}:{port} is OPEN (connect {ms:.1f} ms)"
    except socket.timeout:
        return False, f"TCP port {host}:{port}: TIMEOUT after {timeout}s (filtered by firewall?)"
    except socket.gaierror:
        return False, (f"TCP port {host}:{port}: cannot resolve host '{host}' - check the "
                       f"Host / IP field")
    except ConnectionRefusedError:
        return False, f"TCP port {host}:{port}: CONNECTION REFUSED (no DICOM service listening)"
    except OSError as exc:
        return False, f"TCP port {host}:{port}: {exc}"


def _make_ae(calling_ae: str, timeout: float) -> AE:
    ae = AE(ae_title=(calling_ae or "MODTESTER")[:16])
    ae.acse_timeout = timeout
    ae.dimse_timeout = timeout
    ae.network_timeout = timeout
    ae.connection_timeout = timeout
    return ae


def _assoc_fail_text(assoc, host, port, called) -> str:
    if assoc.is_rejected:
        rj = getattr(assoc, "_rejection", None) or ""
        return (f"Association REJECTED by {called}@{host}:{port} {rj}- check that the "
                f"Called AE title and our Calling AE title are configured on the server")
    if assoc.is_aborted:
        return f"Association ABORTED by {called}@{host}:{port}"
    return f"Association to {called}@{host}:{port} FAILED (no response / connection refused)"


def _track_reject(assoc_holder: dict):
    from pynetdicom import evt

    def on_rej(event):
        try:
            p = event.primitive
            assoc_holder["rj"] = (f"(result={p.result_str}, source={p.source_str}, "
                                  f"reason={p.reason_str}) ")
        except Exception:
            pass
    return [(evt.EVT_REJECTED, on_rej)]


def _associate(ae: AE, host, port, called, holder):
    assoc = ae.associate(host, int(port), ae_title=(called or "ANY-SCP")[:16],
                         evt_handlers=_track_reject(holder))
    if holder.get("rj"):
        assoc._rejection = holder["rj"]
    return assoc


def c_echo(host: str, port: int, called_ae: str, calling_ae: str,
           timeout: float = 10.0) -> tuple[bool, str]:
    ae = _make_ae(calling_ae, timeout)
    ae.add_requested_context(Verification)
    t0 = time.perf_counter()
    holder: dict = {}
    assoc = _associate(ae, host, port, called_ae, holder)
    if not assoc.is_established:
        return False, "C-ECHO: " + _assoc_fail_text(assoc, host, port, called_ae)
    try:
        status = assoc.send_c_echo()
        ms = (time.perf_counter() - t0) * 1000
    finally:
        assoc.release()
    if status and "Status" in status:
        code = status.Status
        ok = code == 0
        return ok, (f"C-ECHO {calling_ae} -> {called_ae}@{host}:{port}: "
                    f"{status_text(code)} (round trip {ms:.0f} ms)")
    return False, "C-ECHO: no response (DIMSE timeout or connection aborted)"


MWL_RETURN_KEYS = [
    "PatientName", "PatientID", "PatientBirthDate", "PatientSex", "AccessionNumber",
    "ReferringPhysicianName", "StudyInstanceUID", "RequestedProcedureID",
    "RequestedProcedureDescription", "AdmissionID", "OtherPatientIDs",
]
SPS_RETURN_KEYS = [
    "Modality", "ScheduledStationAETitle", "ScheduledProcedureStepStartDate",
    "ScheduledProcedureStepStartTime", "ScheduledPerformingPhysicianName",
    "ScheduledProcedureStepDescription", "ScheduledProcedureStepID",
    "ScheduledStationName", "ScheduledProcedureStepLocation",
]


def build_mwl_query(modality: str = "", station_ae: str = "", date: str = "",
                    patient_name: str = "", patient_id: str = "",
                    accession: str = "") -> Dataset:
    ds = Dataset()
    for k in MWL_RETURN_KEYS:
        setattr(ds, k, "")
    ds.PatientName = patient_name or ""
    ds.PatientID = patient_id or ""
    ds.AccessionNumber = accession or ""
    sps = Dataset()
    for k in SPS_RETURN_KEYS:
        setattr(sps, k, "")
    sps.Modality = modality or ""
    sps.ScheduledStationAETitle = station_ae or ""
    sps.ScheduledProcedureStepStartDate = date or ""
    ds.ScheduledProcedureStepSequence = Sequence([sps])
    ds.SpecificCharacterSet = "ISO_IR 100"
    return ds


def mwl_query(host: str, port: int, called_ae: str, calling_ae: str, query: Dataset,
              timeout: float = 30.0) -> tuple[bool, str, list[Dataset]]:
    ae = _make_ae(calling_ae, timeout)
    ae.add_requested_context(ModalityWorklistInformationFind)
    holder: dict = {}
    assoc = _associate(ae, host, port, called_ae, holder)
    if not assoc.is_established:
        return False, "Worklist query: " + _assoc_fail_text(assoc, host, port, called_ae), []
    results: list[Dataset] = []
    final = None
    t0 = time.perf_counter()
    try:
        for status, identifier in assoc.send_c_find(query, ModalityWorklistInformationFind):
            if not status or "Status" not in status:
                final = None
                break
            final = status.Status
            if final in (0xFF00, 0xFF01) and identifier is not None:
                results.append(identifier)
    finally:
        assoc.release()
    ms = (time.perf_counter() - t0) * 1000
    if final is None:
        return False, "Worklist query: no/invalid response (timeout or abort)", results
    ok = final == 0
    return ok, (f"Worklist C-FIND {calling_ae} -> {called_ae}@{host}:{port}: "
                f"{status_text(final)}, {len(results)} worklist item(s) in {ms:.0f} ms"), results


def make_test_image(calling_ae: str) -> Dataset:
    now = _dt.datetime.now()
    meta = FileMetaDataset()
    meta.MediaStorageSOPClassUID = SecondaryCaptureImageStorage
    meta.MediaStorageSOPInstanceUID = generate_uid()
    meta.TransferSyntaxUID = ExplicitVRLittleEndian
    ds = Dataset()
    ds.file_meta = meta
    ds.SOPClassUID = SecondaryCaptureImageStorage
    ds.SOPInstanceUID = meta.MediaStorageSOPInstanceUID
    ds.StudyInstanceUID = generate_uid()
    ds.SeriesInstanceUID = generate_uid()
    ds.PatientName = "TEST^CONNECTIVITY"
    ds.PatientID = "MODTEST-" + now.strftime("%Y%m%d")
    ds.PatientBirthDate = ""
    ds.PatientSex = "O"
    ds.StudyDate = ds.SeriesDate = ds.ContentDate = now.strftime("%Y%m%d")
    ds.StudyTime = ds.SeriesTime = ds.ContentTime = now.strftime("%H%M%S")
    ds.AccessionNumber = "MT" + now.strftime("%H%M%S")
    ds.StudyID = "1"
    ds.SeriesNumber = 1
    ds.InstanceNumber = 1
    ds.Modality = "OT"
    ds.ConversionType = "WSD"
    ds.StudyDescription = "Modality Connectivity Tester - test image"
    ds.SeriesDescription = "Connectivity test"
    ds.StationName = (calling_ae or "MODTESTER")[:16]
    ds.ReferringPhysicianName = ""
    ds.SamplesPerPixel = 1
    ds.PhotometricInterpretation = "MONOCHROME2"
    ds.Rows = ds.Columns = 64
    ds.BitsAllocated = 8
    ds.BitsStored = 8
    ds.HighBit = 7
    ds.PixelRepresentation = 0
    ds.PixelData = bytes(((x + y) * 2) & 0xFF for y in range(64) for x in range(64))
    return ds


def send_test_image(host: str, port: int, called_ae: str, calling_ae: str,
                    timeout: float = 30.0) -> tuple[bool, str]:
    ae = _make_ae(calling_ae, timeout)
    ae.add_requested_context(SecondaryCaptureImageStorage,
                             [ExplicitVRLittleEndian, ImplicitVRLittleEndian])
    holder: dict = {}
    assoc = _associate(ae, host, port, called_ae, holder)
    if not assoc.is_established:
        return False, "C-STORE: " + _assoc_fail_text(assoc, host, port, called_ae)
    ds = make_test_image(calling_ae)
    try:
        accepted = [c for c in assoc.accepted_contexts
                    if c.abstract_syntax == SecondaryCaptureImageStorage]
        if not accepted:
            return False, ("C-STORE: PACS accepted the association but rejected the "
                           "Secondary Capture storage SOP class")
        t0 = time.perf_counter()
        status = assoc.send_c_store(ds)
        ms = (time.perf_counter() - t0) * 1000
    finally:
        assoc.release()
    if status and "Status" in status:
        code = status.Status
        return code == 0 or (code & 0xF000) == 0xB000, (
            f"C-STORE test image {calling_ae} -> {called_ae}@{host}:{port}: "
            f"{status_text(code)} in {ms:.0f} ms  (Patient TEST^CONNECTIVITY, "
            f"ID {ds.PatientID}, SOP Instance {ds.SOPInstanceUID})")
    return False, "C-STORE: no response (DIMSE timeout or connection aborted)"
