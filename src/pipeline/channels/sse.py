# -*- coding: utf-8 -*-
"""上交所官网渠道（备用，仅覆盖沪市 600/601/603/605/688 开头）。

接口为 JSONP 定期公告查询（infodisplay/queryLatestBulletinNew.do），
reportType2=DQGG（定期公告）+ reportType=YEARLY（年报）。
"""
from __future__ import annotations

import json
import re
import time

import requests

from .base import UA, Announcement, Channel

QUERY_URL = "https://query.sse.com.cn/infodisplay/queryLatestBulletinNew.do"
_HEADERS = {"Referer": "https://www.sse.com.cn/disclosure/listedinfo/announcement/"}

_JSONP = re.compile(r"^jsonpCallback\d*\((.*)\)\s*$", re.S)


def _covers(code: str) -> bool:
    return code.startswith(("600", "601", "603", "605", "688"))


class SseChannel(Channel):
    name = "sse"

    def query(self, code: str, year: int, timeout: int = 30) -> list[Announcement]:
        if not _covers(code):
            return []
        params = {
            "jsonCallBack": f"jsonpCallback{int(time.time() * 1000) % 100000}",
            "isPagination": "true",
            "productId": code,
            "keyWord": "",
            "reportType2": "DQGG",
            "reportType": "YEARLY",
            "beginDate": f"{year + 1}-01-01",
            "endDate": f"{year + 1}-12-31",
            "pageHelp.pageSize": "25",
            "pageHelp.pageNo": "1",
            "pageHelp.beginPage": "1",
            "pageHelp.cacheSize": "1",
        }
        resp = self._get(QUERY_URL, timeout, headers=_HEADERS, params=params)
        resp.raise_for_status()
        m = _JSONP.match(resp.text.strip())
        if not m:
            return []
        data = json.loads(m.group(1))
        out = []
        for row in data.get("result") or []:
            title = row.get("TITLE") or row.get("title") or ""
            date = (row.get("SSEDATE") or "")[:10]
            out.append(Announcement(code=code, year=year, title=title,
                                    announce_date=date, handle=row.get("URL") or row.get("url") or ""))
        return out

    def fetch(self, ann: Announcement, timeout: int) -> bytes:
        url = ann.handle if ann.handle.startswith("http") else f"https://www.sse.com.cn{ann.handle}"
        resp = self._get(url, timeout, headers={"Referer": "https://www.sse.com.cn/"})
        resp.raise_for_status()
        return resp.content


def probe(timeout: int = 10) -> str:
    resp = requests.get("https://www.sse.com.cn/", timeout=timeout, headers={"User-Agent": UA})
    resp.raise_for_status()
    return "上交所官网可达"
