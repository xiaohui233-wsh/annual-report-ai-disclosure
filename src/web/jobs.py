# -*- coding: utf-8 -*-
"""
进程内后台任务表：把「日更并出信号」这类几十秒的活挪出事件循环。

不做队列、不做并发写库：同一时刻只允许一个同类任务，重复提交直接拿回正在跑的
任务号。任务日志逐行累加，前端轮询即可看到进度，不必等整件事跑完。
"""
from __future__ import annotations

import threading
import time
import uuid
from typing import Any, Callable

KEEP_SEC = 900.0

_lock = threading.Lock()
_jobs: dict[str, "Job"] = {}
_active: dict[str, str] = {}


class Job:
    def __init__(self, job_id: str, kind: str, fn: Callable[..., Any], log_sink: list[str]):
        self.job_id = job_id
        self.kind = kind
        self.fn = fn
        self.log = log_sink
        self.status = "running"
        self.result: Any = None
        self.error = ""
        self.started_at = time.time()
        self.finished_at = 0.0
        self._thread = threading.Thread(target=self._run, name=f"job-{kind}", daemon=True)

    def _run(self) -> None:
        try:
            self.result = self.fn(log_sink=self.log)
            self.status = "done"
        except Exception as e:  # 任务内部失败要能让前端看到，而不是永远停在 running
            self.error = f"{type(e).__name__}: {e}"
            self.log.append(f"[错误] {self.error}")
            self.status = "error"
        finally:
            self.finished_at = time.time()
            with _lock:
                if _active.get(self.kind) == self.job_id:
                    _active.pop(self.kind, None)

    def start(self) -> None:
        self._thread.start()

    def snapshot(self) -> dict[str, Any]:
        end = self.finished_at or time.time()
        return {
            "job_id": self.job_id,
            "kind": self.kind,
            "status": self.status,
            "log": list(self.log),
            "elapsed": round(end - self.started_at, 1),
            "error": self.error,
            "result": self.result if self.status != "running" else None,
        }


def _prune(now: float) -> None:
    for stale in [
        jid for jid, job in _jobs.items()
        if job.status != "running" and now - job.finished_at > KEEP_SEC
    ]:
        _jobs.pop(stale, None)


def start(fn: Callable[..., Any], *args, kind: str = "live", **kwargs) -> str:
    """
    起一个后台任务；fn 必须接受关键字参数 log_sink（进度行列表）。

    同 kind 已有任务在跑时直接返回它的 job_id，不重复起。
    """
    with _lock:
        now = time.time()
        _prune(now)
        running = _active.get(kind)
        if running is not None and _jobs[running].status == "running":
            return running
        job_id = uuid.uuid4().hex[:12]

        def run(log_sink: list[str]) -> Any:
            return fn(*args, log_sink=log_sink, **kwargs)

        job = Job(job_id, kind, run, [])
        _jobs[job_id] = job
        _active[kind] = job_id
        job.start()
        return job_id


def snapshot(job_id: str) -> dict[str, Any]:
    with _lock:
        _prune(time.time())
        job = _jobs.get(job_id)
        if job is None:
            return {"job_id": job_id, "status": "unknown", "log": [], "elapsed": 0.0}
        return job.snapshot()
