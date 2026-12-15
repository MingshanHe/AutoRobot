# Changelog

Newest version first.

## Not released yet

- AutoRobot also runs from the source on a Mac: `bash scripts/setup.sh`, then `AutoRobot.command`. The window has no title bar there, shortcuts use the command key, keys are stored in the login keychain, and slicers are found in the Applications folders. Only the start was tried on a Mac so far.
- Installers: a setup program for Windows and a disk image for Macs with Apple silicon. They carry their own Python. GitHub builds them for every tag (`.github/workflows/release.yml`), and `python scripts/package.py` builds one on your computer. They are not signed with a certificate, so Windows and macOS warn at the first start. On Windows AutoRobot can update itself; on a Mac it cannot. Nobody has installed the setup program for Windows yet.

## 1.0.0

AutoRobot runs from the source on Windows: `scripts\setup.ps1`, then `AutoRobot.cmd`. There is no installer.

- Describe a robot in words. A model designs it, and you follow every version in 3D with the problems marked on the part.
- The model edits a parametric design with tools, or writes a short script for each printed part. A script runs in Autodesk Fusion or in the built-in geometry kernel.
- Structure, assembly, printability and motion are checked by a separate program. The model cannot change the checks. The motion is simulated with MuJoCo.
- When every check passes: print files as STL and 3MF, a parts list and assembly notes.
- `python -m autorobot create "<description>"` goes the whole way in one call.
- A library of servos, boards, screws and bearings that you can correct.
- Every step of a run is a module. You can turn it off, change it, replace it or add your own.
- Claude, OpenAI and Gemini, services with an OpenAI-compatible address, and local models. Keys are stored in Windows Credential Manager.
- Optional sync with a private GitHub repository of yours, backup and a trash.
- English, Japanese, Chinese and Korean.

Claude Opus 5.5 has designed one simple robot with it, a one-servo swing link. Not verified yet: other models and harder robots, real prints, sync with the real GitHub, and Windows 10. In the real Fusion only simple part scripts have run. See "What is checked and what is not" in the README.
