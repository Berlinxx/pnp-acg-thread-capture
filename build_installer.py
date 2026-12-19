"""Build the Inno Setup per-user Windows installer for PNP ThreadCapture."""

from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent
ISS_PATH = ROOT_DIR / "installer" / "PNP_ThreadCapture.iss"
DIST_EXE = Path(r"C:\dev_cache\pnp_acg\dist\PNP_ThreadCapture\PNP_ThreadCapture.exe")
INSTALLER_DIR = Path(r"C:\dev_cache\pnp_acg\dist\installer")
INSTALLER_EXE = INSTALLER_DIR / "PNP_ThreadCapture_Setup.exe"
SHA256_FILE = INSTALLER_DIR / "SHA256SUMS_INSTALLER.txt"


def find_iscc() -> Path:
    found = shutil.which("ISCC.exe") or shutil.which("ISCC")
    if found:
        return Path(found)

    candidates = [
        Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Inno Setup 6" / "ISCC.exe",
        Path(r"C:\Program Files (x86)\Inno Setup 6\ISCC.exe"),
        Path(r"C:\Program Files\Inno Setup 6\ISCC.exe"),
    ]
    for candidate in candidates:
        if candidate.is_file():
            return candidate

    raise FileNotFoundError("ISCC.exe not found in PATH or standard Inno Setup 6 locations.")


def sha256_file(path: Path, chunk_size: int = 65536) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(chunk_size)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def main() -> int:
    if not DIST_EXE.is_file():
        print(f"ERROR: Missing dist executable: {DIST_EXE}", file=sys.stderr)
        return 1
    if not ISS_PATH.is_file():
        print(f"ERROR: Missing Inno Setup script: {ISS_PATH}", file=sys.stderr)
        return 1

    try:
        iscc = find_iscc()
    except FileNotFoundError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    INSTALLER_DIR.mkdir(parents=True, exist_ok=True)
    print(f"ISCC: {iscc}")
    print(f"Script: {ISS_PATH}")

    proc = subprocess.run([str(iscc), str(ISS_PATH)], cwd=str(ROOT_DIR))
    if proc.returncode != 0:
        print(f"ERROR: ISCC failed with exit code {proc.returncode}", file=sys.stderr)
        return proc.returncode

    if not INSTALLER_EXE.is_file():
        print(f"ERROR: Expected installer not found: {INSTALLER_EXE}", file=sys.stderr)
        return 1

    digest = sha256_file(INSTALLER_EXE)
    size_bytes = INSTALLER_EXE.stat().st_size
    SHA256_FILE.write_text(f"{digest}  {INSTALLER_EXE.name}\n", encoding="utf-8")

    print(f"Installer: {INSTALLER_EXE}")
    print(f"Size: {size_bytes} bytes ({size_bytes / (1024 * 1024):.2f} MB)")
    print(f"SHA256: {digest}")
    print(f"Checksum file: {SHA256_FILE}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
