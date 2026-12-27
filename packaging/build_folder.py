"""Put everything the installed app needs into one folder, for the system this runs on:

    uv run --frozen python packaging/build_folder.py dist/app

A Python of its own, the packages of uv.lock, the Chromium that prints the labels, Pango (its
libraries measure them), the code. ``installed.txt`` tells the app that it is installed
(app/paths.py). Windows and macOS wrap the folder afterwards; on Linux it only serves to test this.
Needs uv, and conda or micromamba (env CONDA_EXE) for Pango.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import tomllib
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
PANGO = "pango=1.56"            # checked against the labels by packaging/check.py
WINDOWS, MACOS = sys.platform == "win32", sys.platform == "darwin"


def run(*args, **env) -> None:
    print("+", *args, flush=True)
    subprocess.run([str(a) for a in args], check=True, cwd=REPO, env=os.environ | env)


def python(out: Path, tmp: Path) -> Path:
    # Without these two, uv would use a Python or an environment that is there already.
    os.environ.pop("VIRTUAL_ENV", None)
    run("uv", "python", "install", "3.12", "--install-dir", tmp / "python", "--no-bin")
    found = [p for p in (tmp / "python").iterdir() if p.is_dir() and not p.is_symlink()
             and p.name.startswith("cpython-3.12.")]
    if len(found) != 1:
        raise SystemExit(f"Expected one Python, found {found}")
    shutil.move(found[0], out / "python")
    exe = out / "python" / ("python.exe" if WINDOWS else "bin/python3")
    run("uv", "export", "--frozen", "--no-dev", "--no-emit-project", "--quiet", "-o", tmp / "packages.txt")
    run("uv", "pip", "install", "--python", exe, "--break-system-packages", "--require-hashes",
        "--link-mode", "copy", "-r", tmp / "packages.txt")
    return exe


def pango(out: Path, tmp: Path) -> None:
    conda = os.environ.get("CONDA_EXE") or shutil.which("micromamba") or shutil.which("conda")
    if not conda:
        raise SystemExit("Neither conda nor micromamba found (CONDA_EXE)")
    env = tmp / "pango"
    run(conda, "create", "-y", "-p", env, "--override-channels", "-c", "conda-forge", PANGO)
    folder, pattern = (env / "Library" / "bin", "*.dll") if WINDOWS else \
        (env / "lib", "*.dylib" if MACOS else "*.so*")
    (out / "pango").mkdir()
    for lib in folder.glob(pattern):
        shutil.copy(lib, out / "pango", follow_symlinks=False)     # three names for one file
    fonts = (env / "Library" if WINDOWS else env) / "etc" / "fonts"
    shutil.copytree(fonts, out / "pango" / "fonts")
    licences = out / "pango" / "licences"
    for record in (env / "conda-meta").glob("*.json"):
        package = json.loads(record.read_text(encoding="utf-8"))
        texts = Path(package.get("extracted_package_dir") or "-") / "info" / "licenses"
        if texts.is_dir():
            shutil.copytree(texts, licences / package["name"])


def main() -> None:
    out = Path(sys.argv[1]).resolve()
    if out.exists():
        raise SystemExit(f"{out} is there already")
    out.mkdir(parents=True)
    with tempfile.TemporaryDirectory() as t:
        tmp = Path(t)
        exe = python(out, tmp)
        run(exe, "-m", "playwright", "install", "--no-shell", "chromium",
            PLAYWRIGHT_BROWSERS_PATH=str(out / "browsers"))
        pango(out, tmp)
    for name in ("app", "alembic"):
        shutil.copytree(REPO / name, out / name, ignore=shutil.ignore_patterns("__pycache__"))
    for name in ("run.py", "alembic.ini", "LICENSE", "NOTICE.md"):
        shutil.copy(REPO / name, out)
    # Compiled now: nothing is to be written into the installed folder later (macOS signs it).
    run(exe, "-m", "compileall", "-q", "--invalidation-mode", "unchecked-hash", "-j", "0",
        out / "app", out / "alembic")
    # -f: what this build has imported is compiled already, dated by its file; copying the app changes that
    # date, and Python would compile it again in the installed folder.
    subprocess.run([exe, "-m", "compileall", "-qq", "-f", "--invalidation-mode", "unchecked-hash", "-j", "0",
                    out / "python"])            # some packages carry files that are no valid Python
    version = tomllib.loads((REPO / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
    (out / "installed.txt").write_text(f"{version}\n", encoding="utf-8")


if __name__ == "__main__":
    main()
