# PNP-ACG Thread Capture Prototype

Offline Windows tool that captures scrollable Messenger threads, exports lossless sequential and merged A4 PDFs, and generates portable SHA-256 chain-of-custody manifests (`+08:00` PHT). No network calls, credentials, or browser automation.

```powershell
# Setup (keep venv off Google Drive)
python -m venv C:\dev_cache\pnp_acg\venv; C:\dev_cache\pnp_acg\venv\Scripts\pip install -r requirements.txt

# Capture + export PDFs + write SHA-256 manifest
C:\dev_cache\pnp_acg\venv\Scripts\python.exe -m src.main --name case_demo --out C:\PNP_Captures --delay 4 --ticks 6

# Verify chain-of-custody offline
C:\dev_cache\pnp_acg\venv\Scripts\python.exe -m src.verify_manifest C:\PNP_Captures\case_demo_YYYYMMDD_HHMMSS
```
