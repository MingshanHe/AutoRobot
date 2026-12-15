"""Builds the installer for the computer it runs on: a setup program on Windows, a disk image on a Mac.

    python scripts/package.py                 build it, then start the packaged app once to see that it works
    python scripts/package.py --out dist      also copy the installer into this folder
    python scripts/package.py --no-start      do not start the packaged app
    python scripts/package.py --tag v1.2.0    stop unless this is the version in app/package.json
    python scripts/package.py --notes 1.2.0   print what CHANGELOG.md says about this version

The installer carries its own Python with the packages of requirements.lock, so the computer it is installed on needs neither Python nor Node.js.
Only files that git tracks go in. The work folder is in your user folder, not in this one, because a synced folder would upload thousands of files.
.github/workflows/release.yml runs this script for every tag v*.
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WIN, MAC = sys.platform == "win32", sys.platform == "darwin"
# A Python that runs from any folder, from https://github.com/astral-sh/python-build-standalone. One file for each system, with its SHA-256.
RUNTIME = ("3.12.16", "20261211")
RUNTIMES = {
    ("Windows", "AMD64"): ("x86_64-pc-windows-msvc", "7e10570ab4d0c7b21560f86ddf8b2214f4192a9ec4428c57b8250adab68755cd"),
    ("Darwin", "arm64"): ("aarch64-apple-darwin", "3bd0bed8be496ce15ab7cd4e6d0426a43d72c238c3e101a618f078b8204ce937"),
}
# What the core looks for next to the package autorobot (see autorobot/paths.py), and what the shell is made of
CORE = ("autorobot", "modules", "tasks", "printers", "library", "app/renderer", "app/locales", "NOTICE")
SHELL = ("main.js", "preload.js", "package.json", "package-lock.json", "electron-builder.yml", "build")
INSTALLERS = ("*.exe", "*.exe.blockmap", "latest.yml", "*.dmg")     # the two in the middle are what an installed AutoRobot on Windows reads to update itself


def run(*cmd, cwd: Path | None = None, env: dict | None = None, check: bool = True) -> int:
    return subprocess.run([str(c) for c in cmd], cwd=cwd, env=env, check=check).returncode


def work_dir() -> Path:
    if MAC:
        return Path.home() / "Library" / "Caches" / "autorobot-package"
    if WIN:
        return Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local") / "autorobot-package"
    return Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "autorobot-package"


def version() -> str:
    return json.loads((ROOT / "app" / "package.json").read_text(encoding="utf-8"))["version"]


def notes(v: str, text: str | None = None) -> str:
    """The section of CHANGELOG.md for one version, without its heading."""
    text = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8") if text is None else text
    m = re.search(rf"^## {re.escape(v)}[ \t]*\r?\n(.*?)(?=^## |\Z)", text, re.M | re.S)
    if not m or not m[1].strip():
        sys.exit(f"CHANGELOG.md says nothing about version {v}.")
    return m[1].strip()


def tracked(*names: str) -> list[str]:
    """Files below these paths that git tracks. A file that is not committed anywhere must not end up in an installer."""
    out = subprocess.run(["git", "ls-files", "-z", "--", *names], cwd=ROOT, capture_output=True, check=True).stdout.decode("utf-8")
    return [f for f in out.split("\0") if f and (ROOT / f).is_file()]


def compile_all(python: Path, folder: Path) -> None:
    # The shell starts Python so that it writes no .pyc files, and without them every start would compile every file again.
    # "unchecked-hash" means that Python trusts these files and does not compare dates, which an installer may change.
    # Some packages carry files that are not meant to compile, so a failure here does not stop the build.
    run(python, "-I", "-m", "compileall", "-qq", "-j", "0", "--invalidation-mode", "unchecked-hash", folder, check=False)


def python_runtime(work: Path) -> Path:
    """<work>/python: the Python of the installer with the locked packages. Made again only when the runtime or the lock file changes."""
    v, day = RUNTIME
    if (platform.system(), platform.machine()) not in RUNTIMES:
        sys.exit(f"No Python runtime is listed for {platform.system()} {platform.machine()}. See RUNTIMES in scripts/package.py.")
    triple, sha = RUNTIMES[platform.system(), platform.machine()]
    lock = ROOT / "requirements.lock"
    home, done = work / "python", work / "python.txt"
    exe = home / ("python.exe" if WIN else "bin/python3")
    stamp = f"{v}+{day} {sha} {hashlib.sha256(lock.read_bytes()).hexdigest()}"
    if exe.exists() and done.exists() and done.read_text(encoding="utf-8") == stamp:
        return exe
    name = f"cpython-{v}+{day}-{triple}-install_only_stripped.tar.gz"
    print(f"Downloading {name}", flush=True)
    with urllib.request.urlopen(f"https://github.com/astral-sh/python-build-standalone/releases/download/{day}/{urllib.parse.quote(name)}", timeout=300) as r:
        data = r.read()
    if hashlib.sha256(data).hexdigest() != sha:
        sys.exit(f"{name} is not the expected file: its SHA-256 differs from the one in scripts/package.py.")
    done.unlink(missing_ok=True)
    shutil.rmtree(home, ignore_errors=True)
    with tarfile.open(fileobj=io.BytesIO(data)) as t:
        t.extractall(work, filter="data")           # the archive has one folder, python
    print("Installing the Python packages into it", flush=True)
    # Only ready-made packages: building one from its source would run its build script and need a compiler
    run(exe, "-I", "-m", "pip", "install", "--disable-pip-version-check", "--no-warn-script-location", "--require-hashes", "--only-binary", ":all:", "--no-compile", "-q", "-r", lock)
    compile_all(exe, home)
    done.write_text(stamp, encoding="utf-8")
    return exe


def core_files(work: Path, python: Path) -> None:
    """<work>/core: the Python program, its modules and data, and the page."""
    dst = work / "core"
    shutil.rmtree(dst, ignore_errors=True)
    for f in tracked(*CORE):
        (dst / f).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / f, dst / f)            # byte for byte: modules and checks are compared by their hash
    compile_all(python, dst / "autorobot")


def shell_files(work: Path) -> Path:
    """<work>/app: the desktop shell with the packages of its lock file."""
    app = work / "app"
    app.mkdir(parents=True, exist_ok=True)
    for old in app.iterdir():
        if old.name != "node_modules":
            shutil.rmtree(old) if old.is_dir() else old.unlink()
    for f in tracked(*(f"app/{name}" for name in SHELL)):
        to = app / Path(f).relative_to("app")
        to.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / f, to)
    npm, node = shutil.which("npm"), shutil.which("node")
    if not npm or not node:
        sys.exit("Node.js was not found. It is needed to build the installer.")
    done, stamp = work / "app.txt", hashlib.sha256((app / "package-lock.json").read_bytes()).hexdigest()
    if not (app / "node_modules").exists() or not done.exists() or done.read_text(encoding="utf-8") != stamp:
        print("Installing Electron and electron-builder", flush=True)
        done.unlink(missing_ok=True)
        run(npm, "ci", "--no-fund", "--no-audit", "--loglevel", "error", cwd=app)
        run(node, "node_modules/electron/install.js", cwd=app)
        done.write_text(stamp, encoding="utf-8")
    return app


def build(work: Path, app: Path) -> Path:
    dist = work / "dist"
    shutil.rmtree(dist, ignore_errors=True)
    # This script never uploads anything, so electron-builder gets no token of GitHub
    env = {k: v for k, v in os.environ.items() if k not in ("GH_TOKEN", "GITHUB_TOKEN")}
    # In a pull request electron-builder signs nothing, to keep a certificate away from code of strangers.
    # The signature of the Mac app is made without a certificate, and without it macOS calls the downloaded app damaged.
    env["CSC_FOR_PULL_REQUEST"] = "true"
    print("Building the installer", flush=True)
    run(shutil.which("node"), "node_modules/electron-builder/cli.js", "--publish", "never", cwd=app, env=env)
    if MAC:
        for found in dist.glob("mac*/AutoRobot.app"):
            if run("codesign", "--verify", "--deep", "--strict", found, check=False):
                sys.exit("The signature of the Mac app is not complete. macOS would call the downloaded app damaged.")
    return dist


def start(dist: Path) -> None:
    """Start the packaged app once with an empty workspace. It takes a picture of its window, reports and quits (--smoke in app/main.js)."""
    found = sorted(dist.glob("win-unpacked/AutoRobot.exe" if WIN else "mac*/AutoRobot.app/Contents/MacOS/AutoRobot"))
    if not found:
        sys.exit(f"The packaged app was not found in {dist}.")
    picture = dist / f"start-{'windows' if WIN else 'mac'}.png"
    print("Starting the packaged app once", flush=True)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        env = {**os.environ, "AUTOROBOT_HOME": str(Path(tmp, "home")), "AUTOROBOT_VAULT": "memory"}       # never the workspace or the keys of this computer
        try:
            code = subprocess.run([str(found[0]), f"--smoke={picture}"], env=env, timeout=400, stdout=subprocess.DEVNULL).returncode
        except subprocess.TimeoutExpired:
            sys.exit("The packaged app did not finish its start within 400 seconds.")
        report = Path(f"{picture}.json")
        said = json.loads(report.read_text(encoding="utf-8")) if report.exists() else {}
        report.unlink(missing_ok=True)
        log = Path(tmp, "home", "logs", "app.log")
        if code or not said.get("ok") or not said.get("packaged"):
            print(json.dumps(said, indent=1))
            print(log.read_text(encoding="utf-8", errors="replace")[-4000:] if log.exists() else "It wrote no log.")
            sys.exit(f"The packaged app did not start (exit code {code}).")
    print(f"It started in {said.get('started', 0):.1f} seconds: {said.get('desktop')}")


def main() -> None:
    p = argparse.ArgumentParser(description="Builds the installer for the computer it runs on.")
    p.add_argument("--out", help="also copy the installer into this folder")
    p.add_argument("--work", help="the work folder (default: a folder in your user folder)")
    p.add_argument("--no-start", action="store_true", help="do not start the packaged app")
    p.add_argument("--tag", help="stop unless this is v + the version in app/package.json")
    p.add_argument("--notes", metavar="VERSION", help="print what CHANGELOG.md says about this version, and do nothing else")
    a = p.parse_args()
    if a.notes:
        sys.stdout.reconfigure(encoding="utf-8")
        print(notes(a.notes))
        return
    if a.tag and a.tag != f"v{version()}":
        sys.exit(f"The tag is {a.tag}, but the files say version {version()}. The tag must be v{version()}.")
    if not (WIN or MAC):
        sys.exit("Installers are built on Windows and on a Mac only.")
    work = Path(a.work).resolve() if a.work else work_dir()
    work.mkdir(parents=True, exist_ok=True)
    python = python_runtime(work)
    core_files(work, python)
    dist = build(work, shell_files(work))
    if not a.no_start:
        start(dist)
    made = sorted(f for pattern in (*INSTALLERS, "start-*.png") for f in dist.glob(pattern))
    if a.out:
        out = Path(a.out).resolve()
        out.mkdir(parents=True, exist_ok=True)
        made = [Path(shutil.copy2(f, out)) for f in made]
    for f in made:
        print(f"{f}  {f.stat().st_size / 1e6:.0f} MB")


if __name__ == "__main__":
    main()
