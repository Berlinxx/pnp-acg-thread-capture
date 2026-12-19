# Investigator Quick Start SOP — PNP-ACG Thread Capture

**Tool:** `PNP_ThreadCapture.exe` (Offline Prototype v1.0.0.0)  
**Scope:** Automated capture of scrollable Messenger threads to lossless PNG, sequential & merged A4 PDFs, and SHA-256 chain-of-custody manifest (`+08:00` PHT).

## 5-Step Operator Flow
1. **Open Messenger** and scroll to the **bottom (newest message)** of the target conversation. Maximize or size the window clearly.
2. **Launch `PNP_ThreadCapture.exe`** from the distributed `PNP_ThreadCapture` folder (keep all files inside the folder together).
3. **Enter Base Name** (case reference without spaces/special characters) and select a **local Output Folder** (recommended: `C:\PNP_Captures`; avoid cloud-synced folders when possible).
4. **Click `Start Capture`**, then during the countdown click inside the Messenger chat window and leave the cursor over the message bubbles. Do not move the mouse until capture completes.
5. **Review Outputs** in the session folder:
   - `raw/` — original uncropped PNG screenshots (`<base>_001.png` ...).
   - `pages/` — sequential single-page PDFs (`<base>_001.pdf` ...).
   - `<base>_MERGED.pdf` — merged A4 PDF in **chronological order** (oldest on Page 1).
   - `manifest.json` & `manifest.txt` — PHT timestamps, metadata, and SHA-256 hashes.

## Failsafe Hotkeys
- **`ESC` or `F9`**: Instant abort (keeps frames already captured and finalizes outputs safely).
- **`Alt+Tab` / Minimize**: Auto-pauses capture immediately; never scrolls another application. Refocus Messenger to resume.
- **GUI Buttons**: `Pause / Resume` and `Stop [ESC / F9]` remain always-on-top.

## Offline Guarantee & Zero-Credential Notice
- Makes **zero network calls** and requires no internet connection.
- Does **not** access browser cookies, passwords, logins, or chat APIs.
- Operates strictly on visible screen pixels and standard Windows scroll events.

## Windows SmartScreen Note
Because this prototype is unsigned, Windows may display *"Windows protected your PC"*:
1. Verify `PNP_ThreadCapture.exe` SHA-256 matches the value in `SHA256SUMS.txt` (`certutil -hashfile PNP_ThreadCapture.exe SHA256`).
2. Click **More info** -> **Run anyway**.

## Evidence Integrity Verification
- **GUI:** Click **`Verify Manifest`** immediately after capture (`PASS` or `TAMPERED`).
- **Offline CLI (Python):** `python -m src.verify_manifest "<session_folder_or_manifest.json>"`
- Verification uses relative paths and works after copying the session folder to USB/archival media.
