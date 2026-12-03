# -*- coding: utf-8 -*-
"""结果可视化 API：图表汇总、表格分页筛选、命中句明细、CSV/Excel 导出。"""
from __future__ import annotations

import io
import json

import pandas as pd
from fastapi import APIRouter, HTTPException
from fastapi.responses import StreamingResponse

from src.config import (AI_FREQ_PARQUET, AI_VARIABLES_PARQUET, LABELS_PARQUET,
                        LLM_CACHE_JSONL)

router = APIRouter()


def _variables() -> pd.DataFrame:
    if not AI_VARIABLES_PARQUET.exists():
        raise HTTPException(404, "暂无识别结果：请先在「识别流程」页完成全流程")
    df = pd.read_parquet(AI_VARIABLES_PARQUET)
    df["year"] = df["year"].astype(int)
    return df


def _filtered(stkcd: str, year: int, disc_level: int) -> pd.DataFrame:
    df = _variables()
    if stkcd:
        df = df[df["stkcd"].astype(str).str.contains(stkcd.strip())]
    if year:
        df = df[df["year"] == year]
    if disc_level is not None and disc_level >= 0:
        df = df[df["disc_level"] == disc_level]
    return df


@router.get("/results/summary")
def summary():
    """图表汇总数据：年度趋势、披露层级分布、分类词频、Top10。"""
    df = _variables()
    by_year = df.groupby("year").agg(
        keys=("stkcd", "size"),
        coverage=("ai_freq_llm", lambda x: float((x > 0).mean())),
        mean_freq=("ai_freq_llm", lambda x: float(x.mean())),
    ).reset_index()
    cat_sums = {c: int(df[c].sum()) for c in
                ("deploy_w", "supply_w", "talk_w", "intent_freq_llm",
                 "mention_freq_llm", "raw_freq")}
    return {
        "total_keys": int(len(df)),
        "confirmed_sent": int(df["n_conf_sent"].sum()),
        "trend": by_year.to_dict("records"),
        "disc_level": {int(k): int(v) for k, v in
                       df["disc_level"].value_counts().sort_index().items()},
        "categories": cat_sums,
        "top": df.nlargest(10, "ai_freq_llm")[
            ["stkcd", "year", "ai_freq_llm", "deploy_w", "supply_w", "talk_w"]
        ].to_dict("records"),
    }


@router.get("/results/table")
def table(page: int = 1, size: int = 50, stkcd: str = "",
          year: int = 0, disc_level: int = -1):
    df = _filtered(stkcd, year, disc_level)
    total = len(df)
    df = df.sort_values(["stkcd", "year"]).iloc[max(0, (page - 1) * size): page * size]
    cols = ["stkcd", "year", "disc_level", "ai_freq_llm", "n_conf_sent",
            "deploy_w", "supply_w", "talk_w", "intent_freq_llm",
            "mention_freq_llm", "raw_freq", "n_char"]
    rows = df[[c for c in cols if c in df.columns]].to_dict("records")
    return {"total": total, "page": page, "rows": rows}


@router.get("/results/sentences")
def sentences(stkcd: str, year: int):
    """命中句明细：词典标签 + LLM 判断结果对照。"""
    if not LABELS_PARQUET.exists():
        raise HTTPException(404, "暂无命中句层：请先跑「AI 词典扫描」与「命中句层」")
    hits = pd.read_parquet(LABELS_PARQUET)
    hits["year"] = hits["year"].astype(int)
    hits = hits[(hits["stkcd"].astype(str).str.zfill(6) == stkcd.zfill(6))
                & (hits["year"] == year)]
    res = {}
    if LLM_CACHE_JSONL.exists():
        for line in LLM_CACHE_JSONL.read_text(encoding="utf-8").splitlines():
            try:
                r = json.loads(line)
                res[r["key"]] = r["res"]
            except json.JSONDecodeError:
                continue
    rows = []
    for r in hits.itertuples():
        key = f"{str(r.stkcd).zfill(6)}|{r.year}|{r.seg_id}"
        llm = res.get(key)
        rows.append({
            "seg_id": int(r.seg_id), "text": r.text,
            "ai_terms": r.ai_terms, "cats_rule": r.cats, "top": r.top,
            "llm_flag": llm["ai_flag"] if llm else None,
            "llm_cats": llm["cats"] if llm else None,
            "llm_rationale": llm["rationale"] if llm else None,
        })
    return {"stkcd": stkcd.zfill(6), "year": year, "rows": rows}


@router.get("/results/export")
def export(fmt: str = "csv", stkcd: str = "", year: int = 0, disc_level: int = -1):
    """导出当前筛选结果：csv / xlsx。"""
    df = _filtered(stkcd, year, disc_level).sort_values(["stkcd", "year"])
    buf = io.BytesIO()
    if fmt == "xlsx":
        df.to_excel(buf, index=False, engine="openpyxl")
        media = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        filename = "ai_variables.xlsx"
    else:
        df.to_csv(buf, index=False, encoding="utf-8-sig")
        media = "text/csv"
        filename = "ai_variables.csv"
    buf.seek(0)
    return StreamingResponse(buf, media_type=media,
                             headers={"Content-Disposition":
                                      f"attachment; filename={filename}"})
