# -*- coding: utf-8 -*-
"""系统自检 API：依赖版本、密钥、数据目录与台账、词典、渠道连通性。"""
from __future__ import annotations

import importlib.metadata

from fastapi import APIRouter

from src.config import (CLEAN_DIR, DATA_DIR, LEXICON_DIR, MDA_PARQUET,
                        REPORT_DIR, SEGMENTS_PARQUET, TEMP_DIR, load_settings)
from src.store import manifest

router = APIRouter()

DEPS = ("fastapi", "uvicorn", "jinja2", "pandas", "pyarrow", "requests",
        "pdfplumber", "python-docx", "PyYAML", "openpyxl")


def _dep_version(name: str) -> str:
    try:
        return importlib.metadata.version(name)
    except importlib.metadata.PackageNotFoundError:
        return "未安装"


def _file_state(p, label: str) -> dict:
    return {"label": label, "exists": bool(p.exists()),
            "size_kb": round(p.stat().st_size / 1024, 1) if p.exists() else 0}


@router.get("/system/checks")
def checks():
    from dotenv import load_dotenv
    import os
    load_dotenv(DATA_DIR.parent / ".env") if (DATA_DIR.parent / ".env").exists() else None
    items: list[dict] = []

    items.append({"label": "Python 依赖", "ok": True, "detail": "；".join(
        f"{d} {_dep_version(d)}" for d in DEPS)})

    key = os.environ.get("DEEPSEEK_API_KEY", "").strip()
    items.append({"label": "LLM 密钥（DEEPSEEK_API_KEY）",
                  "ok": bool(key), "detail": "已配置" if key else "未配置：LLM 判断步骤不可用，其余步骤不受影响"})

    mf = manifest.stats()
    items.append({"label": "年报台账", "ok": mf["total"] > 0,
                  "detail": f"有效年报 {mf['total']} 份（按年：{mf['by_year'] or '无'}）"})
    items.append({"label": "年报原文目录", "ok": REPORT_DIR.exists(),
                  "detail": str(REPORT_DIR)})
    for label, p in (("MD&A 切片", MDA_PARQUET), ("句段层", SEGMENTS_PARQUET),
                     ("词典扫描结果", CLEAN_DIR / "ai_freq.parquet"),
                     ("识别结果", CLEAN_DIR / "ai_variables.parquet")):
        items.append(_file_state(p, label))

    for name in ("ai_terms_v2.csv", "speech_act_v2.csv"):
        p = LEXICON_DIR / name
        items.append(_file_state(p, f"词典 {name}"))

    # 渠道连通性（逐个探测，失败不中断）
    settings = load_settings()
    channels: list[dict] = []
    from src.pipeline.channels.base import UA
    import requests
    probes = {
        "cninfo": "https://www.cninfo.com.cn/new/data/szse_stock.json",
        "szse": "https://www.szse.cn/",
        "sse": "https://www.sse.com.cn/",
    }
    for name in settings.get("download_channels", []):
        url = probes.get(name)
        if not url:
            channels.append({"name": name, "ok": False, "detail": "未知渠道"})
            continue
        try:
            r = requests.get(url, timeout=8, headers={"User-Agent": UA})
            channels.append({"name": name, "ok": r.status_code == 200,
                             "detail": f"HTTP {r.status_code}"})
        except Exception as e:
            channels.append({"name": name, "ok": False, "detail": f"{type(e).__name__}: {str(e)[:80]}"})
    return {"items": items, "channels": channels,
            "settings": {"year_min": settings.get("year_min"),
                         "year_max": settings.get("year_max"),
                         "download_channels": settings.get("download_channels")}}
