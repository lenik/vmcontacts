# Copyright (C) 2026 Lenik <vmcontacts@bodz.net>
# SPDX-License-Identifier: AGPL-3.0-or-later

from __future__ import annotations

import asyncio
import concurrent.futures
import threading


class Worker:
    """A background asyncio loop with a thread pool for blocking calls."""

    def __init__(self, threads: int = 16) -> None:
        self.loop = asyncio.new_event_loop()
        self.pool = concurrent.futures.ThreadPoolExecutor(threads, thread_name_prefix="vmc")
        self.loop.set_default_executor(self.pool)
        self.thread = threading.Thread(target=self.loop.run_forever, name="vmc-loop", daemon=True)
        self.thread.start()

    def submit(self, coro):
        return asyncio.run_coroutine_threadsafe(coro, self.loop)

    def run(self, fn, *args, done=None):
        fut = self.pool.submit(fn, *args)
        if done is not None:
            fut.add_done_callback(done)
        return fut

    def stop(self) -> None:
        if self.loop.is_running():
            async def _drain() -> None:
                tasks = [t for t in asyncio.all_tasks(self.loop) if t is not asyncio.current_task()]
                for task in tasks:
                    task.cancel()
                if tasks:
                    await asyncio.gather(*tasks, return_exceptions=True)
                self.loop.stop()

            asyncio.run_coroutine_threadsafe(_drain(), self.loop)
            self.thread.join(1)
        try:
            self.pool.shutdown(wait=False, cancel_futures=True)
        except TypeError:
            self.pool.shutdown(wait=False)
