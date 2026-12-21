"""Cross-platform PyInstaller script to build the local scheduling engine sidecar.

Outputs to `../desktop/engine-bin/` so `electron-builder` bundles it automatically
into both Windows (.exe) and macOS (.dmg) installers.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path


def main() -> None:
    engine_dir = Path(__file__).resolve().parent
    repo_root = engine_dir.parent
    out_dir = repo_root / "desktop" / "engine-bin"
    dist_tmp = engine_dir / "dist"
    build_tmp = engine_dir / "build"

    if out_dir.exists():
        shutil.rmtree(out_dir)

    cmd = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--clean",
        "--onedir",
        "--name",
        "scheduler-engine",
        "--collect-all",
        "ortools",
        "--collect-submodules",
        "uvicorn",
        "--collect-submodules",
        "fastapi",
        "--hidden-import",
        "openpyxl",
        str(engine_dir / "scheduler_engine" / "sidecar_main.py"),
    ]
    print("Running:", " ".join(cmd), flush=True)
    subprocess.run(cmd, cwd=str(engine_dir), check=True)

    built_folder = dist_tmp / "scheduler-engine"
    if not built_folder.exists():
        raise RuntimeError(f"Expected PyInstaller output folder not found: {built_folder}")

    shutil.copytree(built_folder, out_dir)
    print(f"Sidecar successfully copied to: {out_dir}", flush=True)

    # Clean intermediate PyInstaller build dirs
    if build_tmp.exists():
        shutil.rmtree(build_tmp, ignore_errors=True)
    if dist_tmp.exists():
        shutil.rmtree(dist_tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
