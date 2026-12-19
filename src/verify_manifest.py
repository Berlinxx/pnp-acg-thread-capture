import argparse
from pathlib import Path
import sys

from . import custody


def _resolve_manifest_path(raw: str) -> Path:
    p = Path(raw).expanduser().resolve()
    if p.is_file():
        return p
    if p.is_dir():
        standard = p / "manifest.json"
        if standard.is_file():
            return standard
        matches = sorted(p.glob("*_manifest.json"))
        if len(matches) == 1:
            return matches[0]
        if len(matches) > 1:
            raise ValueError(f"Multiple manifests found in '{p}'. Specify the file path explicitly.")
        raise FileNotFoundError(f"No manifest.json found in '{p}'.")
    raise FileNotFoundError(f"Manifest path not found: '{p}'.")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Verify PNP-ACG chain-of-custody SHA-256 manifest.")
    parser.add_argument("manifest_path", help="Path to manifest.json or session directory.")
    args = parser.parse_args(argv)

    try:
        manifest_file = _resolve_manifest_path(args.manifest_path)
        result = custody.verify_manifest(manifest_file)
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2

    if result["ok"]:
        print(f"PASS: {result['checked']} file(s) verified ({manifest_file.name}).")
        return 0

    print(f"TAMPERED: verification failed for {manifest_file.name}.")
    if result["missing"]:
        print(f"  Missing ({len(result['missing'])}): {', '.join(result['missing'])}")
    if result["mismatched"]:
        print(f"  Mismatched ({len(result['mismatched'])}): {', '.join(result['mismatched'])}")
    if result["invalid_paths"]:
        print(f"  Invalid paths ({len(result['invalid_paths'])}): {', '.join(result['invalid_paths'])}")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
