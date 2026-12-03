# -*- coding: utf-8 -*-
"""下载渠道基类与公告数据结构。"""
from __future__ import annotations

from dataclasses import dataclass

import requests

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/126.0 Safari/537.36")

# 年报标题过滤：命中这些词的公告不是要下载的年报正文
# 注意「年度报告」是「半年度报告」的子串，半年度/季度报告必须显式排除
EXCLUDE_WORDS = ("摘要", "英文", "已取消", "意见函", "提示性公告", "公告的公告",
                 "半年度", "季度", "更正", "修订")
INCLUDE_WORD = "年度报告"


@dataclass
class Announcement:
    """一条待下载的年报公告。"""
    code: str
    year: int
    title: str
    announce_date: str   # YYYY-MM-DD
    # 渠道内部的下载句柄（直链或参数），由各渠道自行解释
    handle: str


def filter_title(title: str) -> bool:
    """标题过滤：含「年度报告」且不含排除词。"""
    if INCLUDE_WORD not in title:
        return False
    return not any(w in title for w in EXCLUDE_WORDS)


class Channel:
    """渠道接口：query 查公告列表，fetch 下载正文。"""
    name = "base"

    def query(self, code: str, year: int) -> list[Announcement]:
        raise NotImplementedError

    def fetch(self, ann: Announcement, timeout: int) -> bytes:
        raise NotImplementedError

    def _get(self, url: str, timeout: int, **kw) -> requests.Response:
        headers = {"User-Agent": UA, **kw.pop("headers", {})}
        return requests.get(url, timeout=timeout, headers=headers, **kw)

    def _post(self, url: str, timeout: int, **kw) -> requests.Response:
        headers = {"User-Agent": UA, **kw.pop("headers", {})}
        return requests.post(url, timeout=timeout, headers=headers, **kw)
