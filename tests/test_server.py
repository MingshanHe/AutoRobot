"""The local service as the page uses it: access, files, and the commands over the WebSocket."""
import asyncio
import io
import json
import os
import re
import sys
import zipfile

import aiohttp
import pytest
from aiohttp import web
from yarl import URL

from conftest import passed_version, sample
from autorobot.server import PLAIN, Server


@pytest.fixture
async def srv(manager):
    s = Server(manager, "tok")
    run = web.AppRunner(s.app())
    await run.setup()
    site = web.TCPSite(run, "127.0.0.1", 0)
    await site.start()
    s.port = site._server.sockets[0].getsockname()[1]
    s.url = f"http://127.0.0.1:{s.port}"
    yield s
    for p in s.parts.values():
        await p.close()
    await manager.shutdown()
    await run.cleanup()


class Page:
    """What the page does: sign in with the address, then send commands and collect events."""

    def __init__(self, url: str, token: str = "tok"):
        self.url, self.token, self.n, self.events = url, token, 0, []

    async def __aenter__(self):
        self.http = aiohttp.ClientSession(cookie_jar=aiohttp.CookieJar(unsafe=True))
        async with self.http.get(f"{self.url}/?token={self.token}", allow_redirects=False) as r:
            assert r.status == 302
        self.ws = await self.http.ws_connect(self.url + "/ws", headers={"Origin": self.url})
        return self

    async def __aexit__(self, *_):
        await self.ws.close()
        await self.http.close()

    async def raw(self, cmd: str, **args) -> dict:
        self.n += 1
        await self.ws.send_str(json.dumps({"id": self.n, "cmd": cmd, "args": args}))
        while True:
            m = json.loads((await asyncio.wait_for(self.ws.receive(), 60)).data)
            if m.get("id") == self.n:
                return m
            self.events.append(m)

    async def __call__(self, cmd: str, **args):
        m = await self.raw(cmd, **args)
        assert m["ok"], m
        return m["data"]

    async def error(self, cmd: str, **args) -> str:
        m = await self.raw(cmd, **args)
        assert not m["ok"], m
        return m["error"]

    async def until(self, test) -> None:
        async with asyncio.timeout(90):
            while not any(test(e) for e in self.events):
                self.events.append(json.loads((await self.ws.receive()).data))

    async def upload(self, data: bytes) -> str:
        async with self.http.post(self.url + "/upload", data=data, headers={"Origin": self.url}) as r:
            assert r.status == 200
            return (await r.json())["id"]


# ---------------------------------------------------------------- who may come in
async def test_nobody_gets_in_without_the_token(srv):
    async with aiohttp.ClientSession() as c:
        for path in ("/", "/?token=nope", "/js/app.js", "/ws", "/files/a/b/v1/design.json", "/exports/a.csv", "/panel/cost-limit/"):
            async with c.get(srv.url + path) as r:
                assert r.status == 403, path


async def test_other_sites_cannot_use_the_service(srv):
    ws = {"Upgrade": "websocket", "Connection": "Upgrade", "Sec-WebSocket-Version": "13", "Sec-WebSocket-Key": "x" * 22 + "=="}
    async with Page(srv.url) as page:
        async with page.http.get(srv.url + "/ws", headers={"Origin": "http://evil.example", **ws}) as r:
            assert r.status == 403
        async with page.http.post(srv.url + "/upload", data=b"x", headers={"Origin": "http://evil.example"}) as r:
            assert r.status == 403
        async with page.http.get(srv.url + "/", headers={"Host": "evil.example"}) as r:
            assert r.status == 403
        async with page.http.get(srv.url + "/") as r:
            assert r.status == 200 and "script-src" in r.headers["Content-Security-Policy"] and r.headers["X-Content-Type-Options"] == "nosniff"


async def test_files_outside_the_folders_are_not_served(srv, sandbox):
    (sandbox / "settings.yaml").write_text("language: en\n")
    async with Page(srv.url) as page:
        for path in ("/..%2f..%2fpyproject.toml", "/%2e%2e/%2e%2e/pyproject.toml", "/exports/..%2fuploads", "/files/x/y/v1/..%2f..%2fsettings.yaml", "/attached/x/..%5csettings.yaml", "/panel/..%2f/"):
            async with page.http.get(URL(srv.url + path, encoded=True)) as r:
                assert r.status == 404, path
        async with page.http.get(srv.url + "/panel/cost-limit/") as r:          # a module without a page
            assert r.status == 404


# ---------------------------------------------------------------- commands
async def test_state_has_what_the_frame_needs(srv):
    async with Page(srv.url) as page:
        s = await page("state")
        assert [e["id"] for e in s["examples"]] == ["swing-link", "swing-link-script", "planar-arm", "gripper", "walking-leg", "small-robot"]
        assert s["settings"]["language"] == "en" and set(s["languages"]) == {"en", "ja", "zh", "ko"}
        assert {"Standard", "Quick draft"} <= set(s["setups"]) and s["printers"] and s["projects"] == [] and s["panels"] == []
        assert "api_key\"" not in json.dumps(s["models"])


async def test_wrong_commands_get_a_sentence(srv):
    async with Page(srv.url) as page:
        assert "no command nope" in await page.error("nope")
        assert "project_get" in await page.error("project_get", wrong=1)
        assert "cannot be" in await page.error("settings_set", key="language", value="fr")
        assert await page.error("settings_set", key="../home", value="x")
        m = await page.raw("project_get", id="../../x")
        assert not m["ok"]
        m = await page.raw("library_get", id="my/nothing")
        assert not m["ok"] and m["tr"]["error"]["k"], "errors can be shown in another language"


async def test_settings_are_kept(srv):
    async with Page(srv.url) as page:
        for key, value in (("language", "ja"), ("theme", "dark"), ("text_size", 125), ("notify", False)):
            assert key in PLAIN
            assert (await page("settings_set", key=key, value=value))[key] == value
        await page("settings_set", key="limits/usd_per_run", value=1.5)
        assert "usd_per_run" in json.dumps((await page("state"))["settings"])
        from autorobot.settings import Settings
        assert Settings().data["language"] == "ja" and Settings().data["limits"]["usd_per_run"] == 1.5


async def test_the_design_tool_can_be_seen_and_chosen(srv, monkeypatch):
    from autorobot.cad import fusion_client
    monkeypatch.setattr(fusion_client, "PORTS", [])                       # never look for a real Fusion in a test
    async with Page(srv.url) as page:
        d = await page("design_tools")
        assert d == {"on": True, "choice": "auto", "fusion": 0, "url": "", "port": 0, "kernel": d["kernel"]} and d["kernel"].startswith("manifold3d ")
        t = await page("design_tools_test", tool="kernel")
        assert t["ok"] and t["triangles"] > 12 and 3400 < t["volume_mm3"] < 3500             # 30 x 20 x 6 less a 5 mm hole
        t = await page("design_tools_test", tool="fusion")
        assert not t["ok"] and "Fusion" in t["problem"]
        await page("modules_value", id="script-design", key="tool", value="kernel")
        assert (await page("design_tools"))["choice"] == "kernel"
        await page("modules_switch", id="script-design", on=False)
        assert (await page("design_tools"))["on"] is False


async def test_the_simulator_can_be_seen_and_tried(srv):
    async with Page(srv.url) as page:
        d = await page("simulators")
        assert d["on"] and d["choice"] == "mujoco" and d["list"] == [{"id": "mujoco", "title": "MuJoCo", "version": d["list"][0]["version"], "ready": True}]
        assert {s["id"]: s["value"] for s in d["settings"]} == {"tracking_limit_deg": 3, "peak_torque_ratio": 0.5}
        t = await page("simulators_test", id="mujoco")
        assert t["ok"] and t["steps"] > 100 and not t["problem"]
        t = await page("simulators_test", id="other")
        assert not t["ok"] and "no simulator" in t["problem"]
        await page("modules_value", id="simulation", key="tracking_limit_deg", value=2)
        assert next(s for s in (await page("simulators"))["settings"] if s["id"] == "tracking_limit_deg")["value"] == 2


async def test_an_example_runs_from_start_to_print_files(srv):
    async with Page(srv.url) as page:
        r = await page("project_example", id="swing-link", model="scripted")
        pid = r["project"]["id"] if "project" in r else r["id"]
        p = await page("project_get", id=pid)
        rid = p["runs"][-1]["id"] if p["runs"] else (await page("run_start", project=pid))["id"]
        await page.until(lambda e: e["event"] == "run" and e["data"]["status"] == "passed")
        assert {"run", "event", "version", "check"} <= {e["event"] for e in page.events}
        v = await page("version_get", project=pid, run=rid, n=3)
        assert v["version"]["status"] == "pass" and {"replay.json", "scene.json", "model.xml"} <= set(v["files"]) and v["params"]["link_len"] == 120
        async with page.http.get(f"{srv.url}/files/{pid}/{rid}/v3/meshes/link.stl") as f:
            assert f.status == 200 and len(await f.read()) > 1000
        key = next(a["key"] for a in v["actions"] if a["key"].endswith(".export"))
        out = await page("version_act", project=pid, run=rid, n=3, action=key, values={})
        assert "print/plate.3mf" in out["files"]
        async with page.http.get(f"{srv.url}/files/{pid}/{rid}/v3/print/plate.3mf?download") as f:
            assert "attachment" in f.headers["Content-Disposition"] and zipfile.is_zipfile(io.BytesIO(await f.read()))
        csv = await page("version_parts_csv", project=pid, run=rid, n=3)
        async with page.http.get(srv.url + csv["url"]) as f:
            assert "M2" in (await f.read()).decode("utf-8-sig")
        turns = await page("run_turns", project=pid, run=rid)
        assert turns["turns"] and await page("run_turn", project=pid, run=rid, n=1)
        assert (await page("state"))["projects"][0]["state"] == "passed"


async def test_change_a_size_and_check_again(srv, manager):
    p, v = await passed_version(manager)
    async with Page(srv.url) as page:
        await page("project_update", id=p["id"], goals=sample("swing-link")["task"]["goals"])
        d = sample("swing-link")["design"]
        d["params"]["link_len"] = 150
        pre = await page("edit_preview", project=p["id"], design=d)
        assert pre["parts"]["link"]["mass_g"] > 0
        new = await page("version_check", project=p["id"], design=d, summary="Longer link", parent={"run": v["run"], "n": v["n"]})
        await page.until(lambda e: e["event"] == "version" and e["data"]["run"] == new["run"] and e["data"]["status"] != "running")
        got = await page("version_get", project=p["id"], run=new["run"], n=new["n"])
        assert got["version"]["status"] == "fail" and any("150" in i["message"] for r in got["reports"] for i in r["items"] if i["level"] == "fail")


async def test_part_of_your_own(srv):
    async with Page(srv.url) as page:
        e = (await page("library_get", id="towerpro/mg996r"))["entry"]
        e |= {"id": "my/servo", "title": "My servo"}
        assert (await page("library_check", entry=e)).get("mesh")
        assert "torque" in json.dumps(await page.raw("library_check", entry={**e, "sim": {**e["sim"], "stall_torque_nm": -1}}))
        assert await page("library_save", entry=e) == "my/servo"
        assert any(x["id"] == "my/servo" and x["mine"] for x in (await page("library_list"))["entries"])
        await page("library_delete", id="my/servo")
        assert "my/servo" not in json.dumps(await page("library_list"))


async def test_module_of_your_own_with_a_page(srv):
    async with Page(srv.url) as page:
        id = await page("modules_create", template="panel", title="Weights")
        assert [f["name"] for f in (await page("modules_files", id=id))["files"]] == ["module.yaml", "panel/index.html"]
        assert (await page("modules_list"))["panels"] == [{"id": id, "title": "Weights", "setups": []}]
        await page("modules_switch", id=id, on=True)
        assert "Standard" in (await page("state"))["panels"][0]["setups"]
        async with page.http.get(f"{srv.url}/panel/{id}/") as r:        # closed off from the app, the files and the network
            csp = r.headers["Content-Security-Policy"]
            assert r.status == 200 and csp.startswith("sandbox allow-scripts;") and "connect-src" not in csp and "allow-same-origin" not in csp
        r = await page("modules_save", id="cost-limit", files={"loop.py": "def broken(:\n"})
        assert not r["ok"] and (await page("modules_files", id="cost-limit"))["diff"] == ""


async def test_backup_and_restore(srv, manager):
    p, _ = await passed_version(manager)
    async with Page(srv.url) as page:
        b = await page("storage_backup")
        async with page.http.get(srv.url + b["url"]) as f:
            data = await f.read()
        await page("project_delete", id=p["id"])
        assert (await page("state"))["projects"] == [] and len((await page("storage_state"))["trash"]) == 1
        up = await page.upload(data)
        assert (await page("storage_inspect", upload=up))["projects"] == 1
        await page("storage_restore", upload=up)
        assert [x["id"] for x in (await page("state"))["projects"]] == [p["id"]]
        assert "expired" in await page.error("storage_inspect", upload="../" + up)


async def test_error_report_has_no_keys_and_no_names(srv, manager):
    async with Page(srv.url) as page:
        await page("models_key", provider="anthropic", key="sk-ant-secret-123456")
        assert "secret" not in json.dumps(await page("state")) + json.dumps(await page("models_list"))
        rep = await page("about_report")
        async with page.http.get(srv.url + rep["url"]) as f:
            z = zipfile.ZipFile(io.BytesIO(await f.read()))
        text = "\n".join(z.read(n).decode("utf-8", "replace") for n in z.namelist())
        assert "secret" not in text and os.path.expanduser("~") not in text and not re.search(r"Users[\\/]+\w", text)


# ---------------------------------------------------------------- as the desktop shell starts it
async def test_started_like_the_shell_does(sandbox):
    """With --watch-stdin the core ends by itself as soon as the shell is gone."""
    p = await asyncio.create_subprocess_exec(sys.executable, "-m", "autorobot", "serve", "--port", "0", "--ready-line", "--watch-stdin",
                                             stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, env={**os.environ, "PYTHONUTF8": "1"})
    try:
        while not (line := (await asyncio.wait_for(p.stdout.readline(), 60)).decode()).startswith("AUTOROBOT_READY "):
            assert line
        url, token = json.loads(line.split(" ", 1)[1])["url"].split("/?token=")
        async with Page(url, token) as page:
            assert (await page("state"))["version"]
        p.stdin.close()
        assert await asyncio.wait_for(p.wait(), 20) == 0
    finally:
        if p.returncode is None:
            p.kill()
