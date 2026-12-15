"""Minimal client for Fusion's built-in MCP server (JSON-RPC over HTTP). Sends one command at a time."""
from __future__ import annotations

import base64
import json
import socket
import urllib.error
import urllib.request
from pathlib import Path
from autorobot.msg import msg

PORTS = [27182, 27181, 27180, 27183, 27184, 27185, 27186, 27179, 27178, 27177, 27176, 27175]
RUN_TIMEOUT = 300


class FusionError(Exception):
    pass


class Fusion:
    def __init__(self, port: int = 0, ports: list[int] | None = None):
        self.url, self.sid, self.n = "", "", 0
        # the default port is often taken by other programs (e.g. MATLAB's server also uses 27182), so identify the tool names; an open port is not enough
        for p in [port] if port else (PORTS if ports is None else ports):
            if self._try(p):
                self.port = p
                return
        raise FusionError("Cannot find the Fusion MCP Server. Open Fusion and enable it under Preferences → General → API.")

    def _post(self, body: dict, timeout: float, notify: bool = False) -> dict | None:
        h = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream"}
        if self.sid:
            h["MCP-Session-Id"] = self.sid
        req = urllib.request.Request(self.url, json.dumps(body).encode(), h, method="POST")
        with urllib.request.urlopen(req, timeout=timeout) as r:
            self.sid = r.headers.get("MCP-Session-Id") or self.sid
            text, kind = r.read().decode("utf-8", "replace"), r.headers.get("Content-Type", "")
        if notify:
            return None
        if "text/event-stream" in kind:
            for line in reversed(text.splitlines()):
                if line.startswith("data:"):
                    j = json.loads(line[5:])
                    if "id" in j:
                        return j
            raise FusionError("Fusion’s reply contains no result")
        return json.loads(text)

    def _rpc(self, method: str, params: dict | None = None, timeout: float = 5) -> dict:
        self.n += 1
        r = self._post({"jsonrpc": "2.0", "id": self.n, "method": method, "params": params or {}}, timeout)
        if "error" in r:
            raise FusionError(str(r["error"].get("message", r["error"])))
        return r["result"]

    def _try(self, port: int) -> bool:
        self.url, self.sid = f"http://127.0.0.1:{port}/mcp", ""
        try:
            socket.create_connection(("127.0.0.1", port), timeout=0.2).close()     # connecting to a closed port takes 2 s on Windows, so probe first
            self._rpc("initialize", {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "autorobot", "version": "1"}}, 2.5)
            self._post({"jsonrpc": "2.0", "method": "notifications/initialized"}, 5, notify=True)
            return any(t["name"] == "fusion_mcp_execute" for t in self._rpc("tools/list").get("tools", []))
        except (OSError, ValueError, KeyError, TypeError, AttributeError, FusionError):
            return False

    def _call(self, name: str, args: dict, timeout: float) -> list[dict]:
        try:
            r = self._rpc("tools/call", {"name": name, "arguments": args}, timeout)
        except TimeoutError as e:
            raise FusionError(msg("No response after {} s. The script may still be running in Fusion. Make sure Fusion is idle before trying again.", f"{timeout:.0f}")) from e
        except OSError as e:
            raise FusionError(msg("Lost the connection to Fusion: {}", e)) from e
        if r.get("isError"):
            raise FusionError("; ".join(c.get("text", "") for c in r.get("content", []))[:2000])
        return r.get("content", [])

    def run(self, script: str, read_only: bool = False, timeout: float = RUN_TIMEOUT) -> str:
        """Run a script and return what it printed. read_only tells Fusion that the script changes no document."""
        out = []
        for c in self._call("fusion_mcp_execute", {"featureType": "script", "object": {"script": script, "readOnly": True} if read_only else {"script": script}}, timeout):
            if c.get("type") != "text":
                continue
            try:
                j = json.loads(c["text"])
            except ValueError:
                out.append(c["text"])
                continue
            if not isinstance(j, dict):
                out.append(c["text"])
                continue
            if j.get("error") or j.get("success") is False:
                raise FusionError(str(j.get("error") or j.get("message"))[:2000])
            out.append(str(j.get("message", c["text"])))
        return "\n".join(out)

    def screenshot(self, path: Path) -> bool:
        args = {"queryType": "screenshot", "direction": "iso-top-right", "width": 1400, "height": 1000, "transparentBackground": False}
        for c in self._call("fusion_mcp_read", args, 60):
            data = c.get("data") if c.get("type") == "image" else None
            if c.get("type") == "text":
                try:
                    data = json.loads(c["text"]).get("base64Data")
                except (ValueError, AttributeError):
                    data = None
            if data:
                path.write_bytes(base64.b64decode(data))
                return True
        return False
