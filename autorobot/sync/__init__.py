"""Sync with a private GitHub repository of the user. AutoRobot has no server of its own.

Sync signs in, decides when to sync and tells the interface what happened. One sync is engine.Pass, and docs/sync.md describes what goes where.
"""
from __future__ import annotations

import asyncio
import re
import sys
import time
import traceback
from typing import Any
from urllib.parse import urlsplit

from ..msg import msg, pack
from ..vault import vault
from .conflicts import settle
from .engine import Book, Pass, check_repo
from .github import API, WEB, GitHub, GitHubError

TOKEN, REFRESH = "github/token", "github/refresh"       # names in the vault
WAIT = 5.0                                              # seconds after the last reason to sync. Several runs that end together make one sync
BACKOFF = (60, 120, 300, 900, 1800, 3600)


class Sync:
    def __init__(self, manager: Any, api: str = API, web: str = WEB):
        self.m = manager
        self.gh = GitHub(lambda: vault().get(TOKEN), api, web, self._renew)
        self.book = Book()
        self.lock = asyncio.Lock()              # one sync at a time
        self.busy = False
        self.problem = ""
        self.next_try: float | None = None
        self.code: dict | None = None
        self._limit = 0.0                       # GitHub accepts no requests before this time
        self._fails = 0
        self._shas: dict = {}
        self._timer: asyncio.TimerHandle | None = None
        self._jobs: set[asyncio.Task] = set()
        self._poll: asyncio.Task | None = None
        self._renewing = asyncio.Lock()
        self._closed = False

    # ------------------------------------------------------------ for the interface
    def _set(self, key: str, value: Any) -> None:
        self.m.settings.set(f"github/{key}", value)

    def _get(self, key: str) -> Any:
        return self.m.settings.get(f"github/{key}")

    def state(self) -> dict:
        signed = bool(vault().get(TOKEN))
        return pack({"signed_in": signed, "login": (self.book.d.get("login") or "") if signed else "", "client_id": bool(self._get("client_id")), "repo": self._get("repo") or "",
                     "private": self.book.d.get("private"), "when": self._get("when"), "traces": bool(self._get("traces")), "busy": self.busy, "last": self.book.d.get("last"), "problem": self.problem,
                     "next_try": self.next_try, "conflicts": [{k: v for k, v in c.items() if k != "files"} for c in self.book.conflicts.values()], "code": self.code})

    async def _emit(self) -> dict:
        s = self.state()
        await self.m.emit("sync", s)
        return s

    # ------------------------------------------------------------ signing in
    async def token(self, token: str) -> dict:
        """Sign in with a token that the user made on GitHub for one repository."""
        token = (token or "").strip()
        if not re.fullmatch(r"[\x21-\x7e]{10,300}", token):
            raise ValueError(msg("This does not look like a token. Copy it again without spaces"))
        if token.startswith("ghp_"):
            raise ValueError(msg("This is a classic token. It opens all your repositories. Make a fine-grained token for one repository instead"))
        try:
            await self._signed_in(token)
        except GitHubError as e:
            raise GitHubError(msg("GitHub does not accept this token"), e.kind) if e.kind == "auth" else e
        return await self._emit()

    async def _signed_in(self, token: str, refresh: str | None = None) -> None:
        user = await self.gh.user(token)
        vault().set(TOKEN, token)
        vault().set(REFRESH, refresh) if refresh else vault().delete(REFRESH)
        self.book.put(login=str(user.get("login") or ""))
        self.problem, self._limit = "", 0.0
        self._stop_poll()
        self.later()

    async def login(self) -> dict:
        """Sign in in the browser. The user types the code there, and this asks GitHub until that has happened."""
        client = self._get("client_id")
        if not client:
            raise ValueError(msg("Signing in with the browser is not set up in this version. Use a token"))
        self._stop_poll()
        d = await self.gh.device_start(client)
        if "device_code" not in d:
            raise ValueError(_login_error(d))
        uri = str(d.get("verification_uri") or "")
        good = urlsplit(uri).scheme in ("https", urlsplit(self.gh.web).scheme) and urlsplit(uri).netloc == urlsplit(self.gh.web).netloc
        self.code = {"user_code": str(d["user_code"]), "verification_uri": uri if good else f"{self.gh.web}/login/device", "expires": time.time() + float(d.get("expires_in") or 900)}
        self.problem = ""
        self._poll = asyncio.create_task(self._wait_for_user(client, d["device_code"], float(d.get("interval") or 5), self.code["expires"]))
        return await self._emit()

    async def _wait_for_user(self, client: str, device: str, every: float, until: float) -> None:
        try:
            while True:
                await asyncio.sleep(every)
                if time.time() > until:
                    raise ValueError(_login_error({"error": "expired_token"}))
                try:
                    d = await self.gh.device_poll(client, device)
                    if d.get("access_token"):
                        self._poll = None                   # _signed_in stops the polling, which is this task
                        await self._signed_in(d["access_token"], d.get("refresh_token"))
                        break
                except GitHubError as e:
                    if e.kind not in ("offline", "limit"):
                        raise
                    continue
                if d.get("error") == "slow_down":
                    every = max(every + 5, float(d.get("interval") or 0))
                elif d.get("error") != "authorization_pending":
                    raise ValueError(_login_error(d))
        except ValueError as e:
            self.problem = e.args[0]
        self.code = None
        await self._emit()

    def _stop_poll(self) -> None:
        if self._poll:
            self._poll.cancel()
        self._poll = self.code = None

    async def _renew(self, old: str) -> bool:
        """Sign-ins through the browser last 8 hours. GitHub gives a new one for the refresh token, which works once."""
        async with self._renewing:
            now, client, refresh = vault().get(TOKEN), self._get("client_id"), vault().get(REFRESH)
            if now != old:                      # another request was faster
                return bool(now)
            if not client or not refresh:
                return False
            d = await self.gh.refresh(client, refresh)
            if not d.get("access_token"):
                return False
            vault().set(TOKEN, d["access_token"])
            vault().set(REFRESH, d.get("refresh_token") or refresh)
            return True

    async def logout(self) -> dict:
        """Forget the sign-in. The workspace and the repository stay as they are."""
        self._stop_poll()
        self._cancel()
        vault().delete(TOKEN)
        vault().delete(REFRESH)
        self.book.put(login="")
        self.problem, self._fails = "", 0
        return await self._emit()

    # ------------------------------------------------------------ the repository
    def _need_token(self) -> None:
        if not vault().get(TOKEN):
            raise ValueError(msg("Sign in to GitHub first"))

    async def repos(self) -> list[dict]:
        self._need_token()
        rows = await self.gh.repos()
        return [{"full_name": r["full_name"], "private": bool(r.get("private")), "writable": bool((r.get("permissions") or {}).get("push")) and not r.get("archived")} for r in rows]

    async def choose(self, repo: str) -> dict:
        self._need_token()
        repo = (repo or "").strip().removeprefix("https://github.com/").removesuffix(".git").strip("/")
        if not re.fullmatch(r"[\w-][\w.-]*/[\w.-]+", repo, re.A) or repo.split("/")[1] in (".", ".."):
            raise ValueError(msg("Write the repository as name/repository"))
        r = await self.gh.repo(repo)
        check_repo(r, r.get("full_name") or repo)
        async with self.lock:                   # a sync with the old repository may still be running
            with self.book.work():
                if not self._get("repo"):       # the settings start again, also when the repository was used before. Nothing that is missing in them was removed on purpose
                    self.book.files.pop("settings.yaml", None)
                self._use(r.get("full_name") or repo)
                self.book.d["private"] = True
                self.book.save()
        self.problem = ""
        self.later()
        return await self._emit()

    def _use(self, repo: str) -> None:
        if self._get("repo") != repo:
            self._set("repo", repo)
        self.book.reset(repo)

    async def set_when(self, value: str) -> dict:
        if value not in ("auto", "manual"):
            raise ValueError(msg("There is no option {}", value))
        self._set("when", value)
        if value == "auto":
            self.later()
        else:
            self._cancel()
        return await self._emit()

    async def set_traces(self, on: bool) -> dict:
        self._set("traces", bool(on))
        self.later()
        return await self._emit()

    async def resolve(self, id: str, keep: str) -> dict:
        async with self.lock:
            with self.book.work():
                await asyncio.to_thread(settle, self.book, id, keep)
            self.m.modules.scan()
            from ..library import reload_library
            reload_library()
        self.later()
        return await self._emit()

    # ------------------------------------------------------------ when to sync
    def later(self) -> None:
        """There may be something new. Syncs a little later in the background, if the user wants that."""
        if self._get("when") == "auto" and self._get("repo") and vault().get(TOKEN):
            self._plan(max(WAIT, self._limit - time.time()))

    def _plan(self, seconds: float) -> None:
        self._cancel()
        if not self._closed:
            self._timer = asyncio.get_running_loop().call_later(seconds, self._start)

    def _cancel(self) -> None:
        if self._timer:
            self._timer.cancel()
        self._timer, self.next_try = None, None

    def _start(self) -> None:
        self._timer = None
        t = asyncio.create_task(self.now())
        self._jobs.add(t)
        t.add_done_callback(self._jobs.discard)

    async def now(self) -> dict:
        """Sync now. Problems are in the returned state, and what can be repeated is repeated later."""
        async with self.lock:
            if not self._closed:
                await self._sync()
        return self.state()

    async def _sync(self) -> None:
        self._cancel()
        repo = self._get("repo")
        if not vault().get(TOKEN) or not repo:
            self.problem = msg("Sign in to GitHub first") if repo or not vault().get(TOKEN) else msg("Choose a repository first")
            await self._emit()
            return
        self.busy, self.problem = True, ""
        await self._emit()
        again: float | None = None
        try:
            with self.book.work():
                try:
                    await self._run(repo)
                finally:
                    self.book.save()
            self._fails = 0
        except GitHubError as e:
            self.problem = e.args[0]
            if e.kind == "limit":
                again = self._limit = max(e.again or 0, time.time() + 1)
            elif e.kind in ("offline", "moved"):
                again = time.time() + BACKOFF[min(self._fails, len(BACKOFF) - 1)]
                self._fails += 1
        except Exception as e:                  # a bug. The workspace is as consistent as after a broken connection
            traceback.print_exc(file=sys.stderr)
            self.problem = msg("The sync stopped because of an error in AutoRobot: {}", f"{type(e).__name__}: {e}"[:300])
        finally:
            self.busy = False
        if again:                               # also when the user syncs by hand: the click is not forgotten
            self._plan(again - time.time())
            self.next_try = again
        await self._emit()

    async def _run(self, repo: str) -> None:
        r = await self.gh.repo(repo)            # a renamed repository answers with its new name
        if r.get("full_name") and r["full_name"] != repo:
            if self.book.d.get("repo") == repo:
                self.book.d["repo"] = r["full_name"]
            repo = r["full_name"]
        self._use(repo)
        self.book.d["private"] = r.get("private") is True
        if not self.book.d.get("login"):
            self.book.d["login"] = str((await self.gh.user()).get("login") or "")
        self.book.d["last"] = pack(await Pass(self.m, self.gh, self.book, repo, bool(self._get("traces")), self._shas).run())

    async def close(self) -> None:
        self._closed = True
        self._cancel()
        jobs = [*self._jobs, *([self._poll] if self._poll else [])]
        for t in jobs:
            t.cancel()
        await asyncio.gather(*jobs, return_exceptions=True)
        await self.gh.close()


def _login_error(d: dict) -> str:
    texts = {"expired_token": "The code has expired. Start again", "token_expired": "The code has expired. Start again", "access_denied": "You canceled the sign-in on GitHub",
             "device_flow_disabled": "The GitHub App of this version does not allow signing in with a code", "incorrect_client_credentials": "The GitHub client ID of this version is wrong"}
    e = str(d.get("error") or "")
    return msg(texts[e]) if e in texts else msg("GitHub refused the sign-in: {}", str(d.get("error_description") or e or "?")[:200])


__all__ = ["GitHubError", "Sync"]
