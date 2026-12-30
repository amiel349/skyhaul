"""The entry point of the test container: ``forward.py PORT=HOST:PORT... -- COMMAND...``

The tests expect the stack's services on 127.0.0.1, where ``make e2e`` finds them. In the
container only the services' own addresses exist, so this listens on 127.0.0.1 and passes each
connection on. It ends with the command's exit code.

Standard library only: it runs before, and beside, the test environment.
"""

from __future__ import annotations

import asyncio
import contextlib
import sys
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass

CHUNK = 65536


@dataclass(frozen=True)
class Forward:
    port: int
    host: str
    host_port: int


def parse(arguments: Sequence[str]) -> tuple[list[Forward], list[str]]:
    split = arguments.index("--")
    forwards = []
    for argument in arguments[:split]:
        port, _, target = argument.partition("=")
        host, _, host_port = target.rpartition(":")
        forwards.append(Forward(int(port), host, int(host_port)))
    return forwards, list(arguments[split + 1 :])


async def _pipe(source: asyncio.StreamReader, target: asyncio.StreamWriter) -> None:
    with contextlib.suppress(OSError):
        while data := await source.read(CHUNK):
            target.write(data)
            await target.drain()
        target.write_eof()  # only this direction has ended


Handler = Callable[[asyncio.StreamReader, asyncio.StreamWriter], Awaitable[None]]


def _to(forward: Forward) -> Handler:
    async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            up_reader, up_writer = await asyncio.open_connection(forward.host, forward.host_port)
        except OSError:
            writer.close()
            return
        await asyncio.gather(_pipe(reader, up_writer), _pipe(up_reader, writer))
        for end in (up_writer, writer):
            end.close()

    return handle


async def run(forwards: Sequence[Forward], command: Sequence[str]) -> int:
    servers = [await asyncio.start_server(_to(f), "127.0.0.1", f.port) for f in forwards]
    try:
        process = await asyncio.create_subprocess_exec(*command)
        return await process.wait()
    finally:
        for server in servers:
            server.close()


def main() -> int:
    code = asyncio.run(run(*parse(sys.argv[1:])))
    return code if code >= 0 else 128 - code  # killed by a signal, as a shell reports it


if __name__ == "__main__":
    sys.exit(main())
