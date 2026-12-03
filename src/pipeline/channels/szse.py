# -*- coding: utf-8 -*-
"""深交所官网渠道（备用，仅覆盖深市 000/001/002/003/300/301 开头）。"""
from __future__ import annotations

import json

import requests

from .base import UA, Announcement, Channel

LIST_URL = "https://www.szse.cn/api/disc/announcement/annList"
DOWNLOAD_URL = "https://disc.szse.cn/download"
# 深交所定期报告页面 Referer 与 AJAX 头缺一不可，否则返回维护页
_HEADERS = {
    "Content-Type": "application/json",
    "Referer": "https://www.szse.cn/disclosure/listed/fixed/index.html",
    "X-Request-Type": "ajax",
    "X-Requested-With": "XMLHttpRequest",
    "User-Agent": UA,
}


def _covers(code: str) -> bool:
    return code.startswith(("000", "001", "002", "003", "300", "301"))


class SzseChannel(Channel):
    name = "szse"

    def query(self, code: str, year: int, timeout: int = 30) -> list[Announcement]:
        if not _covers(code):
            return []
        payload = {
            "seDate": [f"{year + 1}-01-01", f"{year + 1}-12-31"],
            "stock": [code],
            "channelCode": ["fixed_disc"],
            "pageNum": 1,
            "pageSize": 30,
        }
        resp = self._post(LIST_URL, timeout, headers=_HEADERS,
                          data=json.dumps(payload).encode())
        resp.raise_for_status()
        out = []
        for ann in resp.json().get("data") or []:
            title = ann.get("title", "")
            date = (ann.get("publishTime") or ann.get("time") or "")[:10]
            out.append(Announcement(code=code, year=year, title=title,
                                    announce_date=date, handle=ann.get("attachPath", "")))
        return out

    def fetch(self, ann: Announcement, timeout: int) -> bytes:
        resp = self._get(DOWNLOAD_URL + ann.handle, timeout)
        resp.raise_for_status()
        return resp.content


def probe(timeout: int = 10) -> str:
    resp = requests.get("https://www.szse.cn/", timeout=timeout, headers={"User-Agent": UA})
    resp.raise_for_status()
    return "深交所官网可达"
