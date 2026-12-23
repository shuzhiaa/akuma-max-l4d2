"""One serial background lane, with explicit cancellation before execution only."""
from __future__ import annotations

import queue
from collections import deque
from dataclasses import dataclass, replace
from threading import Condition, Thread
from time import strftime
from typing import Any, Callable


@dataclass
class Work:
    number: int
    label: str
    key: str
    changes_files: bool
    state: str = "等候中"
    detail: str = ""
    clock: str = ""


class WorkQueue:
    def __init__(self):
        self._cv = Condition()
        self._items: dict[int, Work] = {}
        self._waiting = deque()
        self._next = 0
        self._closed = False
        self.events: queue.SimpleQueue = queue.SimpleQueue()
        self._thread = Thread(target=self._loop, name="akuma-operations", daemon=True)
        self._thread.start()

    def submit(self, label: str, key: str, action: Callable[[], Any], changes_files=False) -> int:
        with self._cv:
            if self._closed:
                raise ValueError("队列已关闭。")
            live = [j for j in self._items.values() if j.state in {"等候中", "处理中"}]
            if any(j.key == key for j in live):
                raise ValueError("这项任务已经在队列中。")
            if len(live) >= 30:
                raise ValueError("队列已满，请等待或取消等候中的任务。")
            # Bounded history. Never evict pending or active jobs.
            if len(self._items) >= 150:
                oldest = next((i for i, j in self._items.items() if j.state not in {"等候中", "处理中"}), None)
                if oldest is not None:
                    self._items.pop(oldest)
            self._next += 1
            job = Work(self._next, label, key, changes_files, clock=strftime("%H:%M:%S"))
            self._items[job.number] = job
            self._waiting.append((job, action))
            self._cv.notify()
            return job.number

    def records(self) -> list[Work]:
        with self._cv:
            return [replace(j) for j in self._items.values()]

    def cancel(self, number: int) -> bool:
        with self._cv:
            j = self._items.get(number)
            if j is None or j.state != "等候中":
                return False
            j.state, j.detail = "已取消", "未执行"
            self.events.put((number, j.state, None))
            return True

    def close(self) -> bool:
        """Do not abandon a committing write. Read-only calls can expire in the background."""
        with self._cv:
            if any(j.changes_files and j.state == "处理中" for j in self._items.values()):
                return False
            self._closed = True
            for j, _ in self._waiting:
                self.cancel(j.number)
            self._cv.notify_all()
            return True

    def _loop(self) -> None:
        while True:
            with self._cv:
                self._cv.wait_for(lambda: self._waiting or self._closed)
                if self._closed:
                    return
                job, action = self._waiting.popleft()
                if job.state == "已取消":
                    continue
                job.state = "处理中"
            try:
                result = action()
            except Exception as exc:
                detail = " ".join(str(exc).split())[:800] or type(exc).__name__
                state = "已取消" if getattr(exc, "code", None) == "cancelled" else "失败"
                with self._cv:
                    job.state, job.detail = state, detail
                self.events.put((job.number, state, detail))
            else:
                with self._cv:
                    job.state, job.detail = "已完成", ""
                self.events.put((job.number, "已完成", result))
