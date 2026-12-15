"""Reading lines from the parent process.

On Windows a thread must not sit in a blocking read of stdin: while it does, loading any DLL hangs inside the C runtime, and starting
a child process then freezes the whole program. So this looks at the pipe a few times a second and reads only what is there.
"""
from __future__ import annotations

import asyncio
import os
import sys
from typing import AsyncIterator


async def chunks() -> AsyncIterator[bytes]:
    """Ends when the other side closes the pipe, also when it crashed."""
    fd = sys.stdin.fileno()
    if os.name == "nt":
        import _winapi
        import msvcrt
        h = msvcrt.get_osfhandle(fd)
        while True:
            try:
                n = _winapi.PeekNamedPipe(h, 0)[0]
                if n:
                    yield os.read(fd, n)
                    continue
            except OSError:
                return
            await asyncio.sleep(0.04)
    else:
        loop = asyncio.get_running_loop()
        reader = asyncio.StreamReader()
        await loop.connect_read_pipe(lambda: asyncio.StreamReaderProtocol(reader), sys.stdin)
        while data := await reader.read(65536):
            yield data


async def lines() -> AsyncIterator[str]:
    buf = b""
    async for data in chunks():
        buf += data
        *done, buf = buf.split(b"\n")
        for line in done:
            if line.strip():
                yield line.decode("utf-8")


async def closed() -> None:
    async for _ in chunks():
        pass
