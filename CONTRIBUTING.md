# Contributing

Bug reports, corrections of part dimensions and new modules are welcome.

**A problem with the app.** Open an issue and say what you did, what you expected and what happened. **Settings > About > Save a report** makes a file with the log and without keys or designs. Look through it before you attach it.

**A wrong dimension in the library.** Name the part and where the right number comes from: a drawing, a data sheet, or how you measured it.

**Code.**

1. Set up the source as described in the [README](README.md#start).
2. Keep a change small and about one thing. Comments say why, in plain English.
3. Texts that a user can see need all four languages in `app/locales`. A test fails when one is missing.
4. Every new check or tool needs a test.
5. Run `python -m pytest -q` and `python scripts/scan_secrets.py --new` before you open a pull request.

You do not have to change this repository to add a check or a tool. Write a module and share its folder.

**Dependencies.** Change `pyproject.toml`, then write `requirements.lock` and `requirements-dev.lock` again with the `uv pip compile` command in their first line. Keep `mujoco` at the same version as `app/renderer/vendor/mujoco`.

**A new version.** Set the version in `autorobot/__init__.py`, `pyproject.toml`, `app/package.json` and `app/package-lock.json`, and write the changes under a heading with that version at the top of `CHANGELOG.md`. Then push the tag, for example `v1.2.0`. GitHub runs the tests, builds the installers for Windows and for a Mac, and puts them into a draft release with those notes. Try the installers, then publish the draft. `python scripts/package.py` builds the installer for your own computer.

By contributing you agree that your work is published under the [Apache License 2.0](LICENSE).
