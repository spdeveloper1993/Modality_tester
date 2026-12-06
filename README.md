# Modality Connectivity Tester (portable)

**Developed by SP** · *Built by vibe coding*

`dist\ModalityTester.exe` is a single portable exe. **Nothing is installed**: no Python, no
Npcap or other capture driver. Copy it to a USB stick or any folder and run it. It saves
`settings.json` and `logs\` next to the exe. Windows asks for Administrator rights (UAC)
when it starts, because Windows only allows packet capture as Administrator.

**Download:** [latest release](https://github.com/spdeveloper1993/Modality_tester/releases/latest)

## Screenshots

**PACS image transfer:** status cards for Ping, DICOM port, C-ECHO and the port mirror, a live
modality-to-PACS flow line, and every image the modality sends with the PACS response.

![PACS image transfer](docs/screenshots/pacs.png)

**Modality worklist:** connection settings and query filters, the queries the modality sends,
and every worklist item the server returns to it.

![Modality worklist](docs/screenshots/worklist.png)

**Associations:** each DICOM association with its calling / called AE titles, the result
(accepted, rejected with reason, or aborted) and the bytes sent each way.

![Associations](docs/screenshots/associations.png)

**More details (DICOM tags):** select a row and click *More details*, or double-click it, to see
every tag with its name, VR, length and value. Sequences expand, and you can search, copy a
value or save as text.

![DICOM tag viewer](docs/screenshots/tag_viewer.png)

*Screenshots use test servers and made-up patients.*

## Tab 1: PACS image transfer
* **Ping / Port check / C-ECHO / Run all**: checks that the PACS can be reached, that the port is open and that the AE titles are accepted.
* **Send test image**: stores a 64x64 `TEST^CONNECTIVITY` image on the PACS. It asks you to confirm first.
* **Mirror PACS DICOM port**: shows every association and every image the modality sends, plus the PACS response for each one (Success / Warning / Failed with the status code).

## Tab 2: Modality Worklist
* **Ping / Port check / C-ECHO / Query worklist**: runs a C-FIND like a modality would.
* **Mirror Worklist DICOM port**: shows every C-FIND query the modality sends and every worklist item the server returns to the modality.

## Passive capture (default mirror mode)
Passive capture uses the packet capture built into Windows (raw sockets, `SIO_RCVALL`):

1. Copy the exe to the **PACS / worklist server** and run it (click Yes on the UAC prompt).
2. Enter the server's DICOM port (e.g. 104), leave Interface on **All interfaces**, and press **Start mirror**.
3. Send images / run a worklist query on the modality. Everything appears live.

The modality and the server need no changes, and the traffic is never touched.

Limits of driver-less capture:
* It sees only traffic to / from the PC it runs on (all network cards + loopback). Run it on the
  server itself, or on a Windows-based modality console. It cannot watch traffic between two other
  machines on a switch SPAN port; that needs a capture driver.
* IPv4 only.
* If Windows Firewall blocks the DICOM port, incoming packets are not delivered to the capture either.
* If capture starts in the middle of an association, decoding starts at the next DICOM message.
  If packets are dropped under heavy load, only the affected message is skipped and a warning is logged.

## Relay mirror (alternative)
The tool listens on a port and forwards every byte to the real server. On the modality, change the
server IP to this PC. Use it when you cannot run the tool on the server.

## Build from source
```
build.bat
```
Requires Python 3.10+. Tests: `python tests\test_capture_decode.py`, `python tests\test_relay.py`.
Live capture test (as Administrator): `python tests\live_capture_test.py result.txt`.
Regenerate the README screenshots: `python tests\make_screenshots.py`.
