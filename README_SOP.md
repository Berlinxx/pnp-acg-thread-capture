# Investigator Quick Start SOP — PNP-ACG Thread Capture

**Tool:** `PNP_ThreadCapture.exe` (Offline Prototype v1.0.0.0)  
**Defaults:** **A4 Portrait**, **8 mm** printable margins, **Smart Checkpoint (Auto Overlap)**, **Down (Start → Bottom)**.

## 2-Step Operator Flow
1. **Open Messenger** and scroll to the **start (top)** of the target conversation (or bottom if switching Direction to `Up`).
2. **Launch `PNP_ThreadCapture.exe`** from the distributed `PNP_ThreadCapture` folder (keep all files inside the folder together).
3. **Enter Base Name** (case reference without spaces/special characters), select a **local Output Folder** (recommended: `C:\PNP_Captures`), and choose **Paper Size / Orientation**.
4. **Click `1. Fit Browser Window`**, then click the Messenger browser window during the 3-second countdown. Visually verify the text size and starting message position.
5. **Click `2. Start Capture`**, then click inside the Messenger chat bubbles during the countdown. The GUI auto-minimizes so it never appears in screenshots, parks the cursor in the empty right gutter to avoid hover tooltips, and restores automatically when finished.
6. **Review Outputs** in the session folder:
   - `raw/` — original uncropped PNG screenshots (`<base>_001.png` ...).
   - `pages/` — sequential single-page PDFs (`<base>_001.pdf` ...).
   - `<base>_MERGED.pdf` — merged PDF in chronological order with uniform `8 mm` print margins.
   - `manifest.json` & `manifest.txt` — PHT timestamps, continuity metrics (`checkpoint-locked`, overlap %, partial tail), and SHA-256 hashes.
   - Click **`Restore Window`** if you want the browser returned to its original size/position.

## Failsafe Hotkeys
- **`ESC` or `F9`**: Instant abort (works even while the GUI is minimized; keeps captured frames and finalizes outputs safely).
- **`Alt+Tab` / Minimize Browser**: Auto-pauses capture immediately; never scrolls another application. Refocus Messenger to resume.

## Offline Guarantee & Zero-Credential Notice
- Makes **zero network calls** and requires no internet connection.
- Does **not** access browser cookies, passwords, logins, or chat APIs.
- Operates strictly on visible screen pixels and standard Windows scroll events.

## Windows SmartScreen Note
Because this prototype is unsigned, Windows may display *"Windows protected your PC"*:
1. Verify `PNP_ThreadCapture.exe` SHA-256 matches `SHA256SUMS.txt` (`certutil -hashfile PNP_ThreadCapture.exe SHA256`).
2. Click **More info** -> **Run anyway**.

## Evidence Integrity Verification
- **GUI:** Click **`Verify Manifest`** immediately after capture (`PASS` or `TAMPERED`).
- **Offline CLI (Python):** `python -m src.verify_manifest "<session_folder_or_manifest.json>"`
- Check the `Continuity:` line in `manifest.txt` to confirm checkpoint-locked transitions, average overlap %, and zero unexpected gaps.
