# -*- coding: utf-8 -*-
"""年报下载编排：多渠道按序回退，逐条日志，登记台账。

每个 (股票代码, 年份) 依次走配置的渠道列表：query 命中年报公告后 fetch 下载
正文落盘；一个渠道查询失败或无命中即回退下一个。文件按 report_id 存目录，
代码/年份/标题/披露日期全部记录在台账，不依赖文件名。
"""
from __future__ import annotations

import time
from pathlib import Path

from src.store import manifest
from src.config import REPORT_DIR, ensure_dirs
from src.config import load_settings

from .channels import Announcement, filter_title, ordered_channels


def _ext_from_handle(handle: str) -> str:
    """从渠道句柄（通常是直链路径）推断扩展名，默认 pdf。"""
    suffix = Path(handle).suffix.lower().lstrip(".")
    return suffix if suffix in ("pdf", "txt", "docx", "md") else "pdf"


def _try_one(code: str, year: int, channel, interval: float, timeout: int,
             log: list[str]) -> Announcement | None:
    """单渠道查询：返回过滤后的第一条年报公告，无命中/出错返回 None。"""
    try:
        anns = channel.query(code, year, timeout=timeout)
        time.sleep(interval)
    except Exception as e:
        log.append(f"[{channel.name}] {code}:{year} 查询失败：{type(e).__name__}: {str(e)[:120]}")
        return None
    hits = [a for a in anns if filter_title(a.title)]
    if not hits:
        return None
    # 标题精确含「{year}年年度报告」者优先（多渠道列表里可能混入其他定期报告）
    exact = [a for a in hits if f"{year}年年度报告" in a.title]
    return (exact or hits)[0]


def _validate(content: bytes, ext: str) -> None:
    """内容校验：反爬页面会以 200 状态返回 HTML，不能当正文落盘。

    pdf 以 %PDF- 开头，docx 为 zip（PK）；txt/md 无法强校验，仅排除 HTML。
    """
    ok = (content[:5] == b"%PDF-" or content[:2] == b"PK"
          or (ext in ("txt", "md") and content[:1] != b"<"))
    if not ok:
        raise ValueError("返回内容不是有效文件（疑似反爬页面）")


def download_one(code: str, year: int, prefer_channel: str = "",
                 log_sink: list[str] | None = None) -> dict | None:
    """下载一份年报并登记台账；全部渠道无命中返回 None。"""
    log = log_sink if log_sink is not None else []
    settings = load_settings()
    interval = float(settings.get("request_interval", 1.5))
    timeout = int(settings.get("request_timeout", 30))

    for channel in ordered_channels(prefer_channel):
        ann = _try_one(code, year, channel, interval, timeout, log)
        if ann is None:
            continue
        try:
            content = channel.fetch(ann, timeout)
            time.sleep(interval)
            ext = _ext_from_handle(ann.handle)
            _validate(content, ext)
        except Exception as e:
            log.append(f"[{channel.name}] {code}:{year} 下载失败：{type(e).__name__}: {str(e)[:120]}")
            continue
        rid = manifest.new_id()
        dest_dir = REPORT_DIR / rid
        dest_dir.mkdir(parents=True, exist_ok=True)
        (dest_dir / f"report.{ext}").write_bytes(content)
        row = {
            "report_id": rid, "stkcd": code, "year": int(year),
            "title": ann.title, "announce_date": ann.announce_date,
            "source": channel.name, "format": ext,
            "path": (dest_dir / f"report.{ext}").relative_to(REPORT_DIR).as_posix(),
            "status": "active",
        }
        manifest.add([row])
        log.append(f"[{channel.name}] {code}:{year} 已下载 {ann.title}（{ann.announce_date}，{len(content) // 1024} KB）")
        return row
    log.append(f"{code}:{year} 各渠道均无可用年报公告")
    return None


def download_batch(targets: list[tuple[str, int]], prefer_channel: str = "",
                   log_sink: list[str] | None = None) -> dict:
    """批量下载：targets 为 (code, year) 列表。"""
    log = log_sink if log_sink is not None else []
    ensure_dirs()
    ok = 0
    for i, (code, year) in enumerate(targets, 1):
        log.append(f"--- ({i}/{len(targets)}) {code}:{year} ---")
        if download_one(code, year, prefer_channel, log) is not None:
            ok += 1
    log.append(f"批量下载完成：成功 {ok}/{len(targets)}")
    return {"total": len(targets), "ok": ok}
