import hashlib
from pathlib import Path
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parent
BUILD_DIR = Path(r"C:\dev_cache\pnp_acg\build")
DIST_DIR = Path(r"C:\dev_cache\pnp_acg\dist")
APP_NAME = "PNP_ThreadCapture"


def _sha256_file(path: Path, chunk_size: int = 65536) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        while True:
            chunk = fh.read(chunk_size)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def _ensure_pyinstaller() -> None:
    check = subprocess.run(
        [sys.executable, "-c", "import PyInstaller"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    if check.returncode != 0:
        req = ROOT / "requirements-build.txt"
        subprocess.run(
            [sys.executable, "-m", "pip", "install", "--quiet", "-r", str(req)],
            check=True,
        )


def main() -> int:
    _ensure_pyinstaller()
    BUILD_DIR.mkdir(parents=True, exist_ok=True)
    DIST_DIR.mkdir(parents=True, exist_ok=True)

    cmd = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--onedir",
        "--windowed",
        "--name",
        APP_NAME,
        "--version-file",
        str(ROOT / "version_info.txt"),
        "--distpath",
        str(DIST_DIR),
        "--workpath",
        str(BUILD_DIR),
        "--specpath",
        str(BUILD_DIR),
        "--clean",
        "--noconfirm",
        str(ROOT / "run_app.py"),
    ]
    subprocess.run(cmd, check=True, cwd=str(ROOT))

    app_dir = DIST_DIR / APP_NAME
    exe_path = app_dir / f"{APP_NAME}.exe"
    if not exe_path.is_file():
        raise FileNotFoundError(f"Expected binary not found: {exe_path}")

    exe_hash = _sha256_file(exe_path)
    sums_path = app_dir / "SHA256SUMS.txt"
    sums_path.write_text(f"{exe_hash}  {exe_path.name}\n", encoding="utf-8")

    sop_src = ROOT / "README_SOP.md"
    if sop_src.is_file():
        shutil.copy2(sop_src, app_dir / "README_SOP.md")

    total_bytes = sum(p.stat().st_size for p in app_dir.rglob("*") if p.is_file())
    print(f"EXE_PATH={exe_path}")
    print(f"EXE_SIZE_BYTES={exe_path.stat().st_size}")
    print(f"DIST_TOTAL_BYTES={total_bytes}")
    print(f"EXE_SHA256={exe_hash}")
    print(f"SHA256SUMS={sums_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
