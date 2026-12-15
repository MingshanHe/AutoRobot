"""A small GitHub for tests: the endpoints that autorobot.sync uses, on a git object store in memory.

It answers like the real one where that matters: an empty repository refuses the git endpoints with 409, deleting an unknown path is an
error, a reference only moves forward, and archives come from another host.
"""
from __future__ import annotations

import base64
import hashlib
import io
import json
import re
import zipfile
from dataclasses import dataclass, field
from typing import Any, Callable

from aiohttp import web
from aiohttp.test_utils import TestServer


def blob_sha(data: bytes) -> str:
    return hashlib.sha1(b"blob %d\x00" % len(data) + data).hexdigest()


def _sha(kind: str, d: Any) -> str:
    return hashlib.sha1((kind + json.dumps(d, sort_keys=True)).encode()).hexdigest()


@dataclass
class Repo:
    name: str
    private: bool = True
    branch: str = "main"
    write: set[str] = field(default_factory=set)                        # tokens that may write
    read: set[str] = field(default_factory=set)                         # tokens that may only read
    blobs: dict[str, bytes] = field(default_factory=dict)
    trees: dict[str, dict[str, list]] = field(default_factory=dict)     # sha -> {full path: [mode, type, sha]}
    commits: dict[str, dict] = field(default_factory=dict)
    head: str | None = None

    # ------------------------------------------------------------ for the tests
    def files(self) -> dict[str, bytes]:
        return {p: self.blobs[s] for p, (_, t, s) in self.trees[self.commits[self.head]["tree"]].items() if t == "blob" and s in self.blobs} if self.head else {}

    def history(self) -> list[dict]:
        out, c = [], self.head
        while c:
            out.append(self.commits[c])
            c = (self.commits[c]["parents"] or [None])[0]
        return out

    def commit(self, changes: dict[str, bytes | None], modes: dict[str, str] | None = None, message: str = "by hand") -> str:
        """As if somebody else had pushed."""
        tree = dict(self.trees[self.commits[self.head]["tree"]]) if self.head else {}
        for p, d in changes.items():
            if d is None:
                tree.pop(p, None)
            else:
                tree[p] = [(modes or {}).get(p, "100644"), "blob", self.add_blob(d)]
        return self.add_commit(message, self.add_tree(tree), [self.head] if self.head else [], move=True)

    def add_blob(self, data: bytes) -> str:
        s = blob_sha(data)
        self.blobs[s] = data
        return s

    def add_tree(self, tree: dict[str, list]) -> str:
        s = _sha("tree", tree)
        self.trees[s] = tree
        return s

    def add_commit(self, message: str, tree: str, parents: list[str], move: bool = False) -> str:
        c = {"message": message, "tree": tree, "parents": parents, "n": len(self.commits)}
        s = _sha("commit", c)
        self.commits[s] = c
        if move:
            self.head = s
        return s

    def contains(self, commit: str | None, older: str | None) -> bool:
        while commit:
            if commit == older:
                return True
            commit = (self.commits[commit]["parents"] or [None])[0]
        return older is None


class FakeGitHub:
    def __init__(self) -> None:
        self.users: dict[str, str] = {}                 # token -> login
        self.repos: dict[str, Repo] = {}
        self.log: list[tuple[str, str, dict]] = []      # method, path, headers
        self.down = False
        self.remaining: int | None = None               # requests until the rate limit
        self.reset = 0.0
        self.truncate = 10**9                           # longest list of files in one answer
        self.answers: list[tuple[str, str, int, dict, dict]] = []       # method, pattern, status, body, headers: used once each
        self.before_move: Callable[[Repo], None] | None = None
        self.on_request: Callable[[str, str], None] | None = None
        self.device: list[dict] = []                    # answers while the user types the code
        self.refreshes: dict[str, dict] = {}            # refresh token -> answer, once
        self.server: TestServer | None = None

    async def start(self) -> "FakeGitHub":
        app = web.Application(client_max_size=2**28)
        app.router.add_route("*", "/{path:.*}", self.handle)
        self.server = TestServer(app)
        await self.server.start_server()
        return self

    async def stop(self) -> None:
        await self.server.close()

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.server.port}"

    def add(self, name: str, token: str | None = None, private: bool = True) -> Repo:
        r = self.repos[name] = Repo(name, private, write={token} if token else set())
        return r

    def count(self, method: str, pattern: str) -> int:
        return sum(m == method and bool(re.search(pattern, p)) for m, p, _ in self.log)

    # ------------------------------------------------------------ requests
    async def handle(self, req: web.Request) -> web.StreamResponse:
        path = "/" + req.match_info["path"]
        self.log.append((req.method, path, dict(req.headers)))
        if self.down:
            req.transport.close()                       # the connection breaks
            return web.Response()
        for x in list(self.answers):
            if x[0] == req.method and re.search(x[1], path):
                self.answers.remove(x)
                return web.json_response(x[3], status=x[2], headers=x[4])
        if path.startswith("/login/"):
            return await self.login(req, path)
        if path.startswith("/archive/"):                # the other host. It must never see the token
            if "Authorization" in req.headers:
                return web.Response(status=400, text="token on the wrong host")
            return self.zip(path)
        if self.remaining is not None:
            self.remaining -= 1
            if self.remaining < 0:
                return web.json_response({"message": "API rate limit exceeded for user ID 1."}, status=403, headers={"x-ratelimit-remaining": "0", "x-ratelimit-reset": str(int(self.reset))})
        token = req.headers.get("Authorization", "").removeprefix("Bearer ")
        if token not in self.users:
            return web.json_response({"message": "Bad credentials"}, status=401)
        if req.headers.get("User-Agent") != "AutoRobot":
            return web.json_response({"message": "Wrong user agent in a test"}, status=400)
        if self.on_request:
            self.on_request(req.method, path)
        if path == "/user":
            return web.json_response({"login": self.users[token]})
        if path == "/user/repos":
            rows = [self.about(r, token) for r in self.repos.values() if not r.private or token in r.write | r.read]
            n, size = int(req.query["page"]), int(req.query["per_page"])
            return web.json_response(rows[(n - 1) * size:n * size])
        m = re.fullmatch(r"/repos/([^/]+/[^/]+)(/.*)?", path)
        r = self.repos.get(m[1]) if m else None
        if r is None or (r.private and token not in r.write | r.read):
            return web.json_response({"message": "Not Found"}, status=404)
        if req.method != "GET" and token not in r.write:
            return web.json_response({"message": "Resource not accessible by personal access token"}, status=403)
        status, body = await self.git(req, r, m[2] or "", token)
        if status == 302:
            return web.Response(status=302, headers={"Location": body})
        return web.json_response(body, status=status)

    def about(self, r: Repo, token: str) -> dict:
        return {"full_name": r.name, "private": r.private, "visibility": "private" if r.private else "public", "default_branch": r.branch, "archived": False,
                "permissions": {"pull": True, "push": token in r.write, "admin": False}}

    async def git(self, req: web.Request, r: Repo, path: str, token: str) -> tuple[int, Any]:
        body = await req.json() if req.method in ("POST", "PUT", "PATCH") else {}
        if path == "":
            return 200, self.about(r, token)
        if m := re.fullmatch(r"/contents/(.+)", path):
            if req.method != "PUT" or r.head:
                return 422, {"message": "only used for the first file"}
            r.commit({m[1]: base64.b64decode(body["content"])}, message=body["message"])
            return 201, {}
        if r.head is None:
            return 409, {"message": "Git Repository is empty."}
        if m := re.fullmatch(r"/git/ref/heads/(.+)", path):
            return (200, {"object": {"type": "commit", "sha": r.head}}) if m[1] == r.branch else (404, {"message": "Not Found"})
        if m := re.fullmatch(r"/git/commits/(\w+)", path):
            return (200, {"sha": m[1], "tree": {"sha": r.commits[m[1]]["tree"]}}) if m[1] in r.commits else (404, {"message": "Not Found"})
        if m := re.fullmatch(r"/git/trees/(\w+)", path):
            return self.list(r, m[1], "recursive" in req.query)
        if m := re.fullmatch(r"/git/blobs/(\w+)", path):
            if m[1] not in r.blobs:
                return 404, {"message": "Not Found"}
            text = base64.b64encode(r.blobs[m[1]]).decode()
            return 200, {"sha": m[1], "encoding": "base64", "content": "\n".join(text[i:i + 60] for i in range(0, len(text), 60))}
        if m := re.fullmatch(r"/zipball/(\w+)", path):
            return 302, f"http://localhost:{self.server.port}/archive/{r.name}/{m[1]}"
        if path == "/git/blobs":
            return 201, {"sha": r.add_blob(base64.b64decode(body["content"]))}
        if path == "/git/trees":
            return self.make_tree(r, body)
        if path == "/git/commits":
            if body["tree"] not in r.trees or any(p not in r.commits for p in body["parents"]):
                return 422, {"message": "Tree SHA does not exist"}
            return 201, {"sha": r.add_commit(body["message"], body["tree"], body["parents"])}
        if m := re.fullmatch(r"/git/refs/heads/(.+)", path):
            if self.before_move:
                f, self.before_move = self.before_move, None
                f(r)
            if body.get("force") or not r.contains(body["sha"], r.head):
                return 422, {"message": "Update is not a fast forward"}
            r.head = body["sha"]
            return 200, {"object": {"sha": r.head}}
        return 404, {"message": f"the test server has no {req.method} {path}"}

    def list(self, r: Repo, sha: str, recursive: bool) -> tuple[int, dict]:
        if sha not in r.trees:
            return 404, {"message": "Not Found"}
        tree, rows, folders = r.trees[sha], [], {}
        for p, (mode, kind, s) in sorted(tree.items()):
            top, _, rest = p.partition("/")
            if rest and not recursive:
                folders.setdefault(top, {})[rest] = [mode, kind, s]
                continue
            rows.append({"path": p, "mode": mode, "type": kind, "sha": s, "size": len(r.blobs.get(s, b""))})
        rows += [{"path": d, "mode": "040000", "type": "tree", "sha": r.add_tree(t)} for d, t in folders.items()]
        return 200, {"sha": sha, "tree": rows[:self.truncate] if recursive else rows, "truncated": recursive and len(rows) > self.truncate}

    @staticmethod
    def make_tree(r: Repo, body: dict) -> tuple[int, dict]:
        tree = dict(r.trees[body["base_tree"]])
        for e in body["tree"]:
            if "content" in e:
                if "sha" in e:
                    return 422, {"message": "Must supply either tree.sha or tree.content"}
                tree[e["path"]] = [e["mode"], e["type"], r.add_blob(e["content"].encode("utf-8"))]
            elif e["sha"] is None:
                if e["path"] not in tree:
                    return 422, {"message": "GitRPC::BadObjectState"}
                del tree[e["path"]]
            elif e["sha"] not in r.blobs:
                return 422, {"message": f"tree.sha {e['sha']} is not a valid blob"}
            else:
                tree[e["path"]] = [e["mode"], e["type"], e["sha"]]
        return 201, {"sha": r.add_tree(tree)}

    def zip(self, path: str) -> web.Response:
        _, _, owner, name, commit = path.split("/")
        r, out = self.repos[f"{owner}/{name}"], io.BytesIO()
        with zipfile.ZipFile(out, "w") as z:
            for p, (_, _, s) in r.trees[r.commits[commit]["tree"]].items():
                z.writestr(f"{owner}-{name}-{commit[:7]}/{p}", r.blobs[s])
        return web.Response(body=out.getvalue(), content_type="application/zip")

    async def login(self, req: web.Request, path: str) -> web.Response:
        form = await req.post()
        if path == "/login/device/code":
            return web.json_response({"device_code": "dev-1", "user_code": "WDJB-MJHT", "verification_uri": f"{self.url}/login/device", "expires_in": 900, "interval": 0.01})
        if form.get("grant_type") == "refresh_token":
            return web.json_response(self.refreshes.pop(form["refresh_token"], {"error": "bad_refresh_token", "error_description": "The refresh token is incorrect or expired."}))
        return web.json_response(self.device.pop(0) if self.device else {"error": "authorization_pending"})
