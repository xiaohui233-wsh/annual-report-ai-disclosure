# -*- coding: utf-8 -*-
"""识别流程 API：单步/一键全跑（后台任务），进度轮询。"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from src.web import jobs
from src.pipeline.runner import STEP_LABELS, STEPS, run_all, run_step

router = APIRouter()


class RunReq(BaseModel):
    step: str             # STEPS 之一或 "all"
    full: bool = False    # 仅 mda 步：全量重切
    keys: str = ""        # 指定企业-年（mda/qa/freq/hits 步）
    llm_limit: int = 0    # llm 步：只跑前 N 句
    llm_workers: int = 0  # llm 步：并发数覆盖


@router.get("/pipeline/steps")
def steps():
    return [{"key": k, "label": STEP_LABELS[k]} for k in STEPS]


@router.post("/pipeline/run")
def run(req: RunReq):
    if req.step == "all":
        job_id = jobs.start(run_all, llm_limit=req.llm_limit, kind="pipeline")
        return {"job_id": job_id}
    if req.step not in STEPS:
        raise HTTPException(400, f"未知步骤：{req.step}（可选 {'/'.join(STEPS)}/all）")
    kwargs = {}
    if req.step == "mda":
        kwargs = {"full": req.full, "keys": req.keys}
    if req.step in ("qa", "freq", "hits"):
        kwargs = {"keys": req.keys}
    if req.step == "llm":
        kwargs = {"limit": req.llm_limit, "workers": req.llm_workers}
    job_id = jobs.start(run_step, req.step, kind=f"pipe-{req.step}", **kwargs)
    return {"job_id": job_id}


@router.get("/pipeline/job/{job_id}")
def job_status(job_id: str):
    return jobs.snapshot(job_id)
