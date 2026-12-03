# -*- coding: utf-8 -*-
"""元数据台账：每份年报一行，管线寻址的唯一依据。

设计：下载与导入的文件名不可靠（尤其在线下载的公告文件名），因此代码、年份、
标题、披露日期等关键信息统一记录在 data/manifest.csv，下游管线只按台账读文件，
不做任何文件名解析。

列说明：
- report_id    唯一编号（8 位随机十六进制）
- stkcd        6 位股票代码（字符串，保留前导零）
- year         年报所属年份（报告期年份）
- title        公告/文件标题
- announce_date 披露日期（YYYY-MM-DD，导入无法得知时为空）
- source       来源：cninfo/szse/sse（下载）或 local（导入）
- format       文件格式：pdf/txt/docx/md
- path         文件相对 data/reports/ 的路径
- status       active（参与识别）/ dropped（同键更新后的旧文件，仅留档）
"""
from __future__ import annotations

import uuid

import pandas as pd

from src.config import MANIFEST_PATH

COLUMNS = ["report_id", "stkcd", "year", "title", "announce_date",
           "source", "format", "path", "status"]


def new_id() -> str:
    """生成 8 位报表编号。"""
    return uuid.uuid4().hex[:8]


def load() -> pd.DataFrame:
    """读台账；不存在或为空时返回空表（带列）。"""
    if not MANIFEST_PATH.exists():
        return pd.DataFrame(columns=COLUMNS)
    df = pd.read_csv(MANIFEST_PATH, dtype=str).fillna("")
    return df.reindex(columns=COLUMNS)


def save(df: pd.DataFrame) -> None:
    MANIFEST_PATH.parent.mkdir(parents=True, exist_ok=True)
    df.to_csv(MANIFEST_PATH, index=False, encoding="utf-8-sig")


def add(rows: list[dict]) -> pd.DataFrame:
    """追加记录并落盘。重复键（stkcd+year）时旧记录置为 dropped。"""
    df = load()
    incoming = pd.DataFrame(rows, columns=COLUMNS)
    # 同一企业-年只保留最新一条 active（按披露日期，空值视为最旧）
    merged = pd.concat([df, incoming], ignore_index=True)
    merged["announce_date"] = merged["announce_date"].fillna("")
    for (stk, yr), g in merged.groupby(["stkcd", "year"]):
        active = g[g["status"] == "active"]
        if len(active) <= 1:
            continue
        active = active.copy()
        active["_d"] = active["announce_date"].replace("", "0000-00-00")
        active = active.sort_values(["_d", "report_id"], ascending=[False, False])
        drop_ids = active["report_id"].iloc[1:]
        merged.loc[merged["report_id"].isin(drop_ids), "status"] = "dropped"
    save(merged)
    return merged


def remove(report_id: str) -> pd.DataFrame:
    """按编号删除记录（不删文件）。"""
    df = load()
    df = df[df["report_id"] != report_id].reset_index(drop=True)
    save(df)
    return df


def active() -> pd.DataFrame:
    """有效年报（status == active）。"""
    df = load()
    return df[df["status"] == "active"].reset_index(drop=True)


def stats() -> dict:
    """台账概览：分年份、分来源、分格式计数。"""
    df = active()
    return {
        "total": len(df),
        "by_year": df.groupby("year").size().sort_index().to_dict(),
        "by_source": df.groupby("source").size().to_dict(),
        "by_format": df.groupby("format").size().to_dict(),
    }
