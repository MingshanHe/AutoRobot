"""The Fusion module: how the script derives coordinates, protection of an open document, and finding the port. Fusion itself is simulated (fake_fusion.py)."""
import importlib.util
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import numpy as np
import pytest
from conftest import ROOT, assembly, passed_version
from fake_fusion import Component, FakeFusion

from autorobot.sdk import ActionError


def load(name: str):
    """modules/fusion/<name>.py, imported from its path like the app does."""
    spec = importlib.util.spec_from_file_location(f"fusion_under_test_{name}", ROOT / "modules" / "fusion" / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _realize(task, fusion, tmp_path):
    asm, rules = assembly(task)
    sc = load("script")
    text = fusion.run(sc.build_script(sc.payload(asm, rules, "v1", tmp_path)))
    return asm, json.loads(text.split("RESULT ", 1)[1])


@pytest.mark.parametrize("task", ["swing-link", "planar-arm", "gripper"])
def test_native_matches_reference(task, tmp_path):
    asm, r = _realize(task, FakeFusion(), tmp_path)
    assert set(r["parts"]) == set(asm.parts) and not r["problems"]
    for pid, p in r["parts"].items():
        assert p["bodies"] == 1
        assert p["volume"] == pytest.approx(asm.parts[pid].solid.volume(), rel=0.01)
        assert np.abs(np.array(p["bbox"]) - asm.parts[pid].bbox).max() < 0.1


def test_an_existing_document_is_not_touched(tmp_path):
    f = FakeFusion()
    f.root.occurrences.addNewComponent(type("M", (), {"m": np.eye(4)})())
    with pytest.raises(RuntimeError, match="was left alone"):
        _realize("swing-link", f, tmp_path)
    assert len(f.root.occurrences) == 1 and not f.tags


def test_a_document_that_is_not_a_parametric_design_is_refused(tmp_path):
    f = FakeFusion()
    f.design.designType = 0
    with pytest.raises(RuntimeError, match="Design history is off"):
        _realize("swing-link", f, tmp_path)


def test_a_second_version_keeps_the_first(tmp_path):
    f = FakeFusion()
    _realize("swing-link", f, tmp_path)
    _realize("swing-link", f, tmp_path)
    assert [o.isLightBulbOn for o in f.root.occurrences] == [False, True]
    assert isinstance(f.root.occurrences[0].component, Component)


def test_the_script_is_plain_text_that_needs_nothing_from_the_app(tmp_path):
    asm, rules = assembly("swing-link")
    sc = load("script")
    data = sc.payload(asm, rules, "label", tmp_path)
    text = sc.build_script(data)
    assert json.loads(json.dumps(data)) == data and "autorobot" not in text.replace("AutoRobot", "") and "def run(" in text


class _Mcp(BaseHTTPRequestHandler):
    tools: list = []
    fusion: FakeFusion

    def log_message(self, *a):
        pass

    def do_POST(self):
        m = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if "id" not in m:
            self.send_response(202)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        if m["method"] == "initialize":
            r = {"serverInfo": {"name": "MCP Server Adapter"}}
        elif m["method"] == "tools/list":
            r = {"tools": [{"name": n} for n in self.tools]}
        else:
            a = m["params"]["arguments"]
            if m["params"]["name"] == "fusion_mcp_read":
                r = {"content": [{"type": "text", "text": json.dumps({"base64Data": "iVBORw0KGgo="})}]}
            else:
                try:
                    r = {"content": [{"type": "text", "text": json.dumps({"success": True, "message": self.fusion.run(a["object"]["script"])})}]}
                except Exception as e:
                    r = {"content": [{"type": "text", "text": json.dumps({"success": False, "error": str(e)})}]}
        body = f"event: message\ndata: {json.dumps({'jsonrpc': '2.0', 'id': m['id'], 'result': r})}\n\n".encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("MCP-Session-Id", "s1")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def _server(tools, fusion=None):
    h = type("H", (_Mcp,), {"tools": tools, "fusion": fusion})
    s = HTTPServer(("127.0.0.1", 0), h)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    return s


def _server(tools, fusion=None):
    h = type("H", (_Mcp,), {"tools": tools, "fusion": fusion})
    s = HTTPServer(("127.0.0.1", 0), h)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    return s


def test_port_discovery_skips_other_programs(monkeypatch):
    other, real = _server(["matlab_thing"]), _server(["fusion_mcp_execute"])
    c = load("client")
    monkeypatch.setattr(c, "PORTS", [other.server_port, real.server_port])
    assert c.Fusion().port == real.server_port
    monkeypatch.setattr(c, "PORTS", [other.server_port])
    with pytest.raises(c.FusionError, match="Cannot find the Fusion MCP Server"):
        c.Fusion()
    assert c.Fusion(real.server_port).port == real.server_port
    other.shutdown()
    real.shutdown()


def test_the_client_runs_a_script_and_reads_a_screenshot(tmp_path):
    f = FakeFusion()
    s = _server(["fusion_mcp_execute", "fusion_mcp_read"], f)
    c = load("client")
    fx = c.Fusion(s.server_port)
    asm, rules = assembly("swing-link")
    sc = load("script")
    assert "RESULT " in fx.run(sc.build_script(sc.payload(asm, rules, "v1", tmp_path)))
    assert fx.screenshot(tmp_path / "view.png") and (tmp_path / "view.png").read_bytes().startswith(b"\x89PNG")
    with pytest.raises(c.FusionError):
        fx.run("raise RuntimeError('boom')")
    s.shutdown()


async def test_the_realize_action_end_to_end(manager):
    f = FakeFusion()
    s = _server(["fusion_mcp_execute", "fusion_mcp_read"], f)
    manager.modules.copy_setup("Standard", "with fusion")
    manager.modules.switch("with fusion", "fusion", True)
    manager.modules.set_value("with fusion", "fusion", "port", s.server_port)
    p, v = await passed_version(manager, setup="with fusion")
    assert v["status"] == "pass" and "fusion.realize" in [f"fusion.{a['id']}" for a in manager.actions("pass", "with fusion")]
    out = await manager.act(p["id"], v["run"], v["n"], "fusion.realize", {})
    assert {"fusion/assembly.f3d", "fusion/link.stl", "fusion/view.png"} <= set(out["files"]) and "has not been saved" in out["message"]
    rep = next(x for x in manager.store.reports(p["id"], v["run"], v["n"]) if x["check"] == "fusion.consistency")
    assert rep["status"] == "pass", rep
    assert manager.store.version(p["id"], v["run"], v["n"])["status"] == "pass"
    await manager.act(p["id"], v["run"], v["n"], "fusion.realize", {})
    assert [o.isLightBulbOn for o in f.root.occurrences] == [False, True], "building again hides the first build and keeps it"
    s.shutdown()
    with pytest.raises(ActionError, match="Cannot find the Fusion MCP Server"):
        await manager.act(p["id"], v["run"], v["n"], "fusion.realize", {})


async def test_nothing_is_built_in_fusion_by_the_automatic_checks(manager):
    manager.modules.copy_setup("Standard", "with fusion")
    manager.modules.switch("with fusion", "fusion", True)
    p, v = await passed_version(manager, setup="with fusion")
    assert v["status"] == "pass" and not [x for x in manager.store.reports(p["id"], v["run"], v["n"]) if x["check"] == "fusion.consistency"], "Fusion only runs when the user presses the button"
