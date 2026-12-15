"""The repository as a whole: versions, lock files, the secret scan, the syntax of the page, the desktop shell and the icon."""
import json
import re
import shutil
import struct
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import scan_secrets  # noqa: E402

node = pytest.mark.skipif(not shutil.which("node"), reason="Node.js is not installed")
norm = lambda n: re.sub(r"[-_.]+", "-", n).lower()  # noqa: E731


def test_same_version_everywhere():
    read = lambda p: (ROOT / p).read_text(encoding="utf-8")  # noqa: E731
    js = json.loads(read("app/package-lock.json"))
    found = {"autorobot/__init__.py": re.search(r'__version__ = "(.+?)"', read("autorobot/__init__.py"))[1], "pyproject.toml": tomllib.loads(read("pyproject.toml"))["project"]["version"],
             "app/package.json": json.loads(read("app/package.json"))["version"], "app/package-lock.json": js["version"], "app/package-lock.json (packages)": js["packages"][""]["version"],
             "CHANGELOG.md": re.search(r"^## (\d\S*)", read("CHANGELOG.md"), re.M)[1]}
    assert len(set(found.values())) == 1, found


def test_lock_files_cover_every_dependency():
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    main, dev = ((ROOT / f).read_text(encoding="utf-8") for f in ("requirements.lock", "requirements-dev.lock"))
    for text, deps in ((main, project["dependencies"]), (dev, project["optional-dependencies"]["dev"])):
        blocks = re.split(r"^(?=[a-z0-9])", text, flags=re.M)[1:]
        assert all("--hash=sha256:" in b for b in blocks), "a package without a hash"
        missing = {norm(re.match(r"[\w.-]+", d)[0]) for d in deps} - {norm(b.split("==")[0]) for b in blocks}
        assert not missing, f"write the lock files again, with the command in their first line ({missing})"
    # The page replays motions with its own copy of MuJoCo
    page = re.search(r"mujoco/.*?(\d+\.\d+\.\d+)", (ROOT / "app/renderer/vendor/README.md").read_text(encoding="utf-8"))[1]
    assert f"mujoco=={page}" in main


# Invented values, put together here so that the scan does not find them in this file
FAKE = ["key = sk-ant-" + "api03-" + "a1" * 20, "sk-proj-" + "Ab1" * 12, "AIza" + "x" * 35, "ghp_" + "a" * 36, "github_pat_" + "a1" * 25, "AKIA" + "A1" * 8, "-----BEGIN OPENSSH " + "PRIVATE KEY-----",
        'api_key: "' + "0123456789abcdef" * 2 + '"', "someone" + "@" + "gmail.com", "C:" + "\\Users\\" + "somebody\\file", "C:" + "/Users/" + "somebody"]


@pytest.mark.parametrize("text", FAKE)
def test_scan_finds(text):
    assert scan_secrets.scan("x.py", text.encode())


def test_scan_never_repeats_a_key():
    assert all(text not in problem for text in FAKE[:8] for problem in scan_secrets.scan("x.py", text.encode()))


def test_scan_lets_normal_files_pass():
    for ok in ("56861752+MingshanHe@users.noreply.github.com", "actions/checkout@v7.0.1", "you@example.com", "C:\\Users\\you\\AutoRobot", "token = secrets.token_urlsafe(24)", "sk-...", 'key = "ANTHROPIC_API_KEY"'):
        assert scan_secrets.scan("x.py", ok.encode()) == [], ok
    for name in ("report.pdf", ".env", "a/.claude/settings.json", "my.key"):
        assert scan_secrets.scan(name, b"")
    assert not scan_secrets.scan("app/renderer/vendor/three/LICENSE", ("a" + "@" + "b.org").encode())


@pytest.mark.skipif(not (ROOT / ".git").exists() or not shutil.which("git"), reason="not a git checkout")
def test_this_repository_is_clean():
    assert [x for f in scan_secrets.files() for x in scan_secrets.scan(f, (ROOT / f).read_bytes())] == []


@node
def test_javascript_syntax():
    """Page files are checked from stdin as modules: for a module file, plain `node --check` accepts everything."""
    bad = []
    for f in sorted((ROOT / "app").rglob("*.js")):
        if {"vendor", "node_modules"} & set(f.parts):
            continue
        page = "renderer" in f.parts
        r = subprocess.run(["node", "--check", *(["--input-type=module"] if page else [str(f)])], input=f.read_bytes() if page else None, capture_output=True)
        if r.returncode:
            bad.append(f"{f.relative_to(ROOT)}\n{r.stderr.decode('utf-8', 'replace')[:400]}")
    assert not bad, "\n".join(bad)


SHELL = r"""
const fs = require('node:fs'), path = require('node:path'), Module = require('node:module');
const [file, home, outside] = process.argv.slice(2), handlers = {};
process.env.AUTOROBOT_HOME = home;
const app = { isPackaged: false, getPath: () => path.join(home, 'shell'), getVersion: () => '1', setPath() {}, setAppUserModelId() {}, enableSandbox() {}, requestSingleInstanceLock: () => false, exit() {},
  commandLine: { hasSwitch: () => false, getSwitchValue: () => '' } };
const load = Module._load;
Module._load = (name, ...a) => (name === 'electron' ? { app, ipcMain: { handle: (n, f) => { handlers[n] = f; } }, shell: { openPath: async () => '', showItemInFolder() {} } } : load(name, ...a));
const m = new Module(file); m.filename = file; m.paths = [];
m._compile(fs.readFileSync(file, 'utf8') + '\n;module.exports = { TEXT, T, api, plain, str, macSlicers };', file);
const { TEXT, T, api, plain, str, macSlicers } = m.exports;
const used = [...fs.readFileSync(path.join(path.dirname(file), 'preload.js'), 'utf8').matchAll(/calls\(\[([^\]]+)\](?:, '([^']+)')?\)/g)].flatMap(([, names, pre]) => names.split(',').map((n) => (pre ?? '') + n.trim().replace(/'/g, '')));
(async () => {
  let refused = false;
  try { handlers.openPath({ sender: {}, senderFrame: { origin: 'https://example.com' } }, home); } catch { refused = true; }
  const open = (p) => api.openPath(p);
  console.log(JSON.stringify({
    texts: Object.fromEntries(Object.entries(TEXT).map(([k, v]) => [k, Object.entries(v).map(([n, s]) => `${n}${(s.match(/\{\}/g) ?? []).length}`).sort()])),
    zh: T('view'), missing: used.filter((n) => !handlers[n]), used: used.length, refused,
    inside: await open(path.join(home, 'a.txt')), folder: await open(home), dots: await open(path.join(home, '..', 'outside', 'b.txt')), other: await open(path.join(outside, 'b.txt')),
    relative: await open('a.txt'), gone: await open(path.join(home, 'no')), number: await open(5),
    program: await api.openWith(process.execPath, path.join(home, 'a.stl')), file: await api.openWith(process.execPath, path.join(home, 'a.txt')),
    plain: plain('<h2>New</h2>\n<ul><li>One &amp; &lt;two&gt;</li><li>Three</li></ul>'), str: str('a\u0000\nb'),
    apps: macSlicers([path.join(outside, 'Applications'), path.join(outside, 'none')]).map((s) => [s.title, path.relative(outside, s.path).split(path.sep).join('/')]),
  }));
})();
"""


@node
def test_desktop_shell_guards(tmp_path):
    """Runs app/main.js in plain Node.js with a stand-in for Electron. Nothing is opened or started."""
    home, outside = tmp_path / "workspace", tmp_path / "outside"
    home.mkdir()
    outside.mkdir()
    (home / "settings.yaml").write_text("# head\nlanguage: zh\ntheme: dark\n", encoding="utf-8")
    for f in (home / "a.txt", home / "a.stl", outside / "b.txt"):
        f.write_text("x")
    for app in ("BambuStudio.app", "Notes.app", "Original Prusa Drivers/PrusaSlicer.app", "UltiMaker Cura.app"):
        (outside / "Applications" / app).mkdir(parents=True)
    (tmp_path / "run.js").write_text(SHELL, encoding="utf-8")
    r = subprocess.run(["node", str(tmp_path / "run.js"), str(ROOT / "app" / "main.js"), str(home), str(outside)], capture_output=True, encoding="utf-8")
    assert r.returncode == 0, r.stderr
    x = json.loads(r.stdout)
    assert set(x["texts"]) == {"en", "ja", "zh", "ko"} and all(v == x["texts"]["en"] for v in x["texts"].values()), "a text is missing in one language, or {} differs"
    assert x["zh"] == "视图", "the language setting is not read"
    assert x["missing"] == [] and x["used"] == 13, "preload.js asks for something that main.js does not answer"
    assert x["refused"], "another page could use the bridge"
    assert x["inside"] == x["folder"] == ""
    assert all(x[k] for k in ("dots", "other", "relative", "gone", "number")), "a path outside the workspace was opened"
    assert x["program"] and x["file"], "a program that nobody picked was started"
    assert x["plain"] == "New\nOne & <two>\nThree" and x["str"] == "a b"
    assert x["apps"] == [["Bambu Studio", "Applications/BambuStudio.app"], ["PrusaSlicer", "Applications/Original Prusa Drivers/PrusaSlicer.app"], ["Cura", "Applications/UltiMaker Cura.app"]], "slicers of macOS"


def test_icon_has_every_size():
    data = (ROOT / "app/build/icon.ico").read_bytes()
    _, kind, n = struct.unpack_from("<HHH", data)
    assert kind == 1 and {16, 24, 32, 48, 256} <= {data[6 + 16 * i] or 256 for i in range(n)}


def test_workflows_use_pinned_actions():
    for f in (ROOT / ".github/workflows").glob("*.yml"):
        text = f.read_text(encoding="utf-8")
        assert yaml.safe_load(text)["permissions"] == {"contents": "read"}
        for use in re.findall(r"uses: (\S+)", text):
            assert use.startswith("./") or re.fullmatch(r"[\w/-]+@[0-9a-f]{40}", use), use
