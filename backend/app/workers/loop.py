"""One event loop per worker process for the async job bodies.

Engines in the registry and the Redis client pool their connections, and asyncpg/redis
connections belong to the loop that opened them. `asyncio.run` per task would close that
loop after every job and leave the pools holding dead connections, so each worker process
keeps a single loop and runs every job on it.

That only holds if one thread runs the jobs: the shared pools can't be used from loops in
several threads. So the worker must use a process pool (`prefork`, the default) or `solo`;
`StartupChecks` refuses `threads`, `eventlet` and `gevent` (`SUPPORTED_POOLS`). As a second
guard, the loop is per thread, so a second thread gets its own loop instead of re-entering
another thread's running one.
"""

import asyncio
import threading
from collections.abc import Coroutine
from typing import Any

# Celery pool names (`-P`) whose jobs run on one thread per process.
SUPPORTED_POOLS = frozenset({"prefork", "solo"})

_local = threading.local()


def run[T](coro: Coroutine[Any, Any, T]) -> T:
    loop: asyncio.AbstractEventLoop | None = getattr(_local, "loop", None)
    if loop is None or loop.is_closed():
        loop = _local.loop = asyncio.new_event_loop()
    return loop.run_until_complete(coro)
