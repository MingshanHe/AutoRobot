"""The few GitHub requests that the sync needs, as plain HTTPS.

The token is read for every request and only ever goes into the Authorization header. It is not logged and not part of any error.
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import time
import urllib.request
from pathlib import Path
from typing import Any, Awaitable, Callable
from urllib.parse import quote, urlsplit

import aiohttp

from ..msg import msg

API, WEB = "https://api.github.com", "https://github.com"
DEVICE_GRANT = "urn:ietf:params:oauth:grant-type:device_code"


class GitHubError(ValueError):
    """kind: offline, limit (both go away by themselves), auth, forbidden, missing, empty, moved, bad."""

    def __init__(self, text: str, kind: str = "bad", again: float | None = None):
        super().__init__(text)
        self.kind, self.again = kind, again         # again: when GitHub accepts requests again


def git_sha(data: bytes) -> str:
    """The name that git gives to this content."""
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()


def explain(status: int, data: Any, headers: Any) -> GitHubError:
    said = str(data.get("message") or "")[:200] if isinstance(data, dict) else ""
    low = said.lower()
    if status == 401:
        return GitHubError(msg("GitHub does not accept the sign-in any more. Sign in again"), "auth")
    if status == 429 or (status == 403 and (headers.get("x-ratelimit-remaining") == "0" or headers.get("retry-after") or "rate limit" in low)):
        try:
            again = time.time() + float(headers["retry-after"]) if headers.get("retry-after") else float(headers["x-ratelimit-reset"]) if headers.get("x-ratelimit-remaining") == "0" else 0
        except (KeyError, ValueError):
            again = 0
        return GitHubError(msg("GitHub limits the number of requests. The sync goes on later"), "limit", max(again, time.time() + 60))
    if status == 403:
        return GitHubError(msg("GitHub does not allow this. The sign-in needs the permission “Contents: Read and write” for this repository. {}", said), "forbidden")
    if status == 404:
        return GitHubError(msg("The repository was not found, or this sign-in has no access to it"), "missing")
    if status == 409 and "empty" in low:
        return GitHubError(msg("The repository is empty"), "empty")
    if status == 409 or (status == 422 and any(x in low for x in ("fast forward", "reference does not exist", "reference already exists"))):
        return GitHubError(msg("Another computer is syncing at the same moment"), "moved")
    if status >= 500:
        return GitHubError(msg("GitHub has a problem right now ({}). AutoRobot tries again later", status), "offline")
    return GitHubError(msg("GitHub refused the request ({}): {}", status, said), "bad")


class GitHub:
    def __init__(self, token: Callable[[], str | None], api: str = API, web: str = WEB, renew: Callable[[str], Awaitable[bool]] | None = None):
        self.token, self.api, self.web, self.renew = token, api.rstrip("/"), web.rstrip("/"), renew
        self.pause = 0.5                            # before a failed read is tried again
        self._session: aiohttp.ClientSession | None = None
        self._gate = asyncio.Semaphore(8)

    async def close(self) -> None:
        if self._session:
            await self._session.close()
            self._session = None

    def _open(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=None, sock_connect=15, sock_read=90))
        return self._session

    @staticmethod
    def _proxy(url: str) -> str | None:
        """The proxy of the system. aiohttp could find it by itself, but then it would also read ~/.netrc and mix up two sign-ins."""
        u = urlsplit(url)
        if u.hostname in ("127.0.0.1", "localhost") or urllib.request.proxy_bypass(u.hostname or ""):
            return None
        p = urllib.request.getproxies().get(u.scheme)
        return p if p and p.startswith("http") else None

    async def _send(self, method: str, url: str, token: str | None, json: Any = None, form: dict | None = None, save: Path | None = None) -> Any:
        """One request. Returns the answer, or writes it to `save`."""
        head = {"Accept": "application/json" if form is not None else "application/vnd.github+json", "User-Agent": "AutoRobot"}
        if form is None:
            head["X-GitHub-Api-Version"] = "2022-11-28"
        if token:
            head["Authorization"] = f"Bearer {token}"
        try:
            # aiohttp drops the Authorization header when a redirect leads to another host
            async with self._gate, self._open().request(method, url, json=json, data=form, headers=head, proxy=self._proxy(url), allow_redirects=method == "GET") as r:
                if save and r.status == 200:
                    with open(save, "wb") as h:
                        async for chunk in r.content.iter_chunked(2**18):
                            h.write(chunk)
                    return None
                try:
                    data = await r.json(content_type=None)
                except ValueError:
                    data = None
                if 200 <= r.status < 300:
                    return data
                raise explain(r.status, data, r.headers)
        except (aiohttp.ClientError, asyncio.TimeoutError, OSError) as e:
            raise GitHubError(msg("GitHub cannot be reached. AutoRobot tries again later"), "offline") from e

    async def call(self, method: str, path: str, body: Any = None, token: str | None = None, save: Path | None = None) -> Any:
        """A request to the API. Reads are repeated after a short break, writes are not."""
        tries, renewed = 3 if method == "GET" else 1, False
        while True:
            t = token or self.token()
            try:
                return await self._send(method, self.api + path, t, body, save=save)
            except GitHubError as e:
                if e.kind == "auth" and not token and not renewed and t and self.renew and await self.renew(t):
                    renewed = True
                    continue
                tries -= 1
                if e.kind != "offline" or tries < 1:
                    raise
                await asyncio.sleep(self.pause)

    # ------------------------------------------------------------ signing in
    async def device_start(self, client_id: str) -> dict:
        return await self._login("/login/device/code", {"client_id": client_id})

    async def device_poll(self, client_id: str, device_code: str) -> dict:
        return await self._login("/login/oauth/access_token", {"client_id": client_id, "device_code": device_code, "grant_type": DEVICE_GRANT})

    async def refresh(self, client_id: str, refresh_token: str) -> dict:
        return await self._login("/login/oauth/access_token", {"client_id": client_id, "grant_type": "refresh_token", "refresh_token": refresh_token})

    async def _login(self, path: str, form: dict) -> dict:
        d = await self._send("POST", self.web + path, None, form=form)
        if not isinstance(d, dict):
            raise GitHubError(msg("GitHub sent an answer that AutoRobot does not understand"), "bad")
        return d                                    # errors come with status 200 and the field `error`

    async def user(self, token: str | None = None) -> dict:
        return await self.call("GET", "/user", token=token)

    async def repos(self) -> list[dict]:
        out: list[dict] = []
        for page in range(1, 11):
            rows = await self.call("GET", f"/user/repos?per_page=100&sort=pushed&page={page}")
            out += rows
            if len(rows) < 100:
                break
        return out

    # ------------------------------------------------------------ reading a repository
    async def repo(self, name: str) -> dict:
        return await self.call("GET", f"/repos/{name}")

    async def head(self, repo: str, branch: str) -> str | None:
        """None: nothing was ever saved in this repository."""
        try:
            return (await self.call("GET", f"/repos/{repo}/git/ref/heads/{quote(branch, safe='/')}"))["object"]["sha"]
        except GitHubError as e:
            if e.kind in ("empty", "missing"):      # the repository itself was found just before
                return None
            raise

    async def tree_of(self, repo: str, commit: str) -> str:
        return (await self.call("GET", f"/repos/{repo}/git/commits/{commit}"))["tree"]["sha"]

    async def tree(self, repo: str, sha: str, prefix: str = "") -> dict[str, dict]:
        """Every file with its entry. GitHub cuts very long lists off, and then the folders are read one by one."""
        d = await self.call("GET", f"/repos/{repo}/git/trees/{sha}?recursive=1")
        if not d.get("truncated"):
            return {prefix + e["path"]: e for e in d["tree"] if e["type"] != "tree"}
        out = {}
        for e in (await self.call("GET", f"/repos/{repo}/git/trees/{sha}"))["tree"]:
            if e["type"] == "tree":
                out |= await self.tree(repo, e["sha"], f"{prefix}{e['path']}/")
            else:
                out[prefix + e["path"]] = e
        return out

    async def blob(self, repo: str, sha: str) -> bytes:
        data = base64.b64decode((await self.call("GET", f"/repos/{repo}/git/blobs/{sha}"))["content"])
        if git_sha(data) != sha:
            raise GitHubError(msg("A file from GitHub arrived damaged. AutoRobot tries again later"), "offline")
        return data

    async def archive(self, repo: str, commit: str, out: Path) -> None:
        """Everything in one download."""
        await self.call("GET", f"/repos/{repo}/zipball/{commit}", save=out)

    # ------------------------------------------------------------ writing
    async def first_file(self, repo: str, path: str, data: bytes, message: str) -> None:
        """A repository without any commit only accepts this request. It makes the default branch, and after it the others work too."""
        await self.call("PUT", f"/repos/{repo}/contents/{quote(path)}", {"message": message, "content": base64.b64encode(data).decode()})

    async def put_blob(self, repo: str, data: bytes) -> str:
        return (await self.call("POST", f"/repos/{repo}/git/blobs", {"content": base64.b64encode(data).decode(), "encoding": "base64"}))["sha"]

    async def put_tree(self, repo: str, base: str, entries: list[dict]) -> str:
        return (await self.call("POST", f"/repos/{repo}/git/trees", {"base_tree": base, "tree": entries}))["sha"]

    async def put_commit(self, repo: str, message: str, tree: str, parent: str) -> str:
        return (await self.call("POST", f"/repos/{repo}/git/commits", {"message": message, "tree": tree, "parents": [parent]}))["sha"]

    async def move(self, repo: str, branch: str, commit: str) -> None:
        """Fails with the kind `moved` when somebody else was faster. Nothing is ever overwritten by force."""
        await self.call("PATCH", f"/repos/{repo}/git/refs/heads/{quote(branch, safe='/')}", {"sha": commit, "force": False})
