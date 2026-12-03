# -*- coding: utf-8 -*-
"""巨潮资讯网渠道（主渠道，沪深两市年报聚合）。"""
from __future__ import annotations

import datetime as dt
import json
import time

from src.config import DATA_DIR

from .base import Announcement, Channel

QUERY_URL = "https://www.cninfo.com.cn/new/hisAnnouncement/query"
STOCK_URL = "https://www.cninfo.com.cn/new/data/szse_stock.json"
STATIC_URL = "http://static.cninfo.com.cn/"

# 年报类别（巨潮公告分类：年度报告）
CATEGORY_NDBG = "category_ndbg_szsh"

# code -> orgId 映射缓存（巨潮全量股票表，约几 MB，缓存到 data/）
_ORG_CACHE_PATH = DATA_DIR / "_cninfo_stock.json"


class CninfoChannel(Channel):
    name = "cninfo"

    def __init__(self):
        self._session_cache: dict[str, str] | None = None

    def _org_map(self, timeout: int) -> dict[str, str]:
        """全量股票表缓存：code -> orgId（查询接口要求 code,orgId 成对）。"""
        if self._session_cache is not None:
            return self._session_cache
        if _ORG_CACHE_PATH.exists():
            self._session_cache = json.loads(_ORG_CACHE_PATH.read_text(encoding="utf-8"))
            return self._session_cache
        resp = self._get(STOCK_URL, timeout)
        resp.raise_for_status()
        stock_list = resp.json()["stockList"]
        mapping = {s["code"]: s["orgId"] for s in stock_list}
        _ORG_CACHE_PATH.parent.mkdir(parents=True, exist_ok=True)
        _ORG_CACHE_PATH.write_text(json.dumps(mapping, ensure_ascii=False), encoding="utf-8")
        self._session_cache = mapping
        return mapping

    def query(self, code: str, year: int, timeout: int = 30) -> list[Announcement]:
        org_id = self._org_map(timeout).get(code)
        if not org_id:
            return []
        # 年报在报告期次年披露，披露窗口取 year+1 全年
        se_date = f"{year + 1}-01-01~{year + 1}-12-31"
        payload = {
            "pageNum": 1, "pageSize": 30, "column": "szse", "tabName": "fulltext",
            "plate": "", "stock": f"{code},{org_id}", "searchkey": "", "secid": "",
            "category": CATEGORY_NDBG, "trade": "", "seDate": se_date,
            "sortName": "", "sortType": "", "isHLtitle": "true",
        }
        resp = self._post(QUERY_URL, timeout,
                          headers={"Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
                                   "X-Requested-With": "XMLHttpRequest"},
                          data=payload)
        resp.raise_for_status()
        out = []
        for ann in resp.json().get("announcements") or []:
            title = ann.get("announcementTitle", "").replace("<em>", "").replace("</em>", "")
            ts = ann.get("announcementTime")
            date = dt.datetime.fromtimestamp(int(ts) / 1000).strftime("%Y-%m-%d") if ts else ""
            out.append(Announcement(code=code, year=year, title=title,
                                    announce_date=date, handle=ann.get("adjunctUrl", "")))
        return out

    def fetch(self, ann: Announcement, timeout: int) -> bytes:
        resp = self._get(STATIC_URL + ann.handle, timeout)
        resp.raise_for_status()
        return resp.content


def probe(timeout: int = 10) -> str:
    """连通性探测：返回描述或抛异常。"""
    t0 = time.time()
    resp = requests.get(STOCK_URL, timeout=timeout, headers={"User-Agent": UA})
    resp.raise_for_status()
    return f"巨潮资讯可达，耗时 {time.time() - t0:.1f}s"
