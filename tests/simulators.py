"""Local PACS (Storage SCP) and Worklist (MWL SCP) simulators for testing.

    python tests/simulators.py [pacs_port] [mwl_port]
"""
import sys
import threading

from pydicom.dataset import Dataset
from pydicom.sequence import Sequence
from pynetdicom import AE, AllStoragePresentationContexts, evt
from pynetdicom.sop_class import ModalityWorklistInformationFind, Verification

WORKLIST = []
for i, (name, pid, acc, mod) in enumerate([("DOE^JOHN", "P001", "ACC1001", "CT"),
                                           ("SMITH^JANE", "P002", "ACC1002", "MR")]):
    ds = Dataset()
    ds.SpecificCharacterSet = "ISO_IR 100"
    ds.PatientName = name
    ds.PatientID = pid
    ds.PatientBirthDate = "19800101"
    ds.PatientSex = "M" if i == 0 else "F"
    ds.AccessionNumber = acc
    ds.RequestedProcedureID = f"RP{i + 1}"
    ds.RequestedProcedureDescription = f"{mod} Chest"
    ds.ReferringPhysicianName = "WHO^DR"
    ds.StudyInstanceUID = f"1.2.3.4.5.{i + 1}"
    sps = Dataset()
    sps.Modality = mod
    sps.ScheduledStationAETitle = f"{mod}01"
    sps.ScheduledProcedureStepStartDate = "20261201"
    sps.ScheduledProcedureStepStartTime = "093000"
    sps.ScheduledProcedureStepDescription = f"{mod} Chest w/o contrast"
    sps.ScheduledProcedureStepID = f"SPS{i + 1}"
    ds.ScheduledProcedureStepSequence = Sequence([sps])
    WORKLIST.append(ds)


def handle_store(event):
    return 0x0000


def handle_find(event):
    q = event.identifier
    mod = ""
    try:
        mod = q.ScheduledProcedureStepSequence[0].Modality
    except Exception:
        pass
    for ds in WORKLIST:
        if mod and ds.ScheduledProcedureStepSequence[0].Modality != mod:
            continue
        yield 0xFF00, ds


def start(pacs_port=11112, mwl_port=11113, block=True, host="127.0.0.1"):
    pacs = AE(ae_title="SIM_PACS")
    pacs.supported_contexts = AllStoragePresentationContexts
    pacs.add_supported_context(Verification)
    mwl = AE(ae_title="SIM_MWL")
    mwl.add_supported_context(ModalityWorklistInformationFind)
    mwl.add_supported_context(Verification)
    s1 = pacs.start_server((host, pacs_port), block=False,
                           evt_handlers=[(evt.EVT_C_STORE, handle_store)])
    s2 = mwl.start_server((host, mwl_port), block=False,
                          evt_handlers=[(evt.EVT_C_FIND, handle_find)])
    print(f"SIM_PACS on {pacs_port}, SIM_MWL on {mwl_port}")
    if block:
        threading.Event().wait()
    return s1, s2


if __name__ == "__main__":
    args = [int(a) for a in sys.argv[1:3]]
    start(*args)

