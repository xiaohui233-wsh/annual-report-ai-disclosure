# -*- coding: utf-8 -*-
"""年报获取 API：在线下载、本地上传/目录导入、台账列表与删除。"""
from __future__ import annotations

from fastapi import APIRouter, File, HTTPException, UploadFile
from pydantic import BaseModel

from src.web import jobs
from src.pipeline.channels import channel_names
from src.pipeline.download import download_batch
from src.pipeline.import_local import import_directory, infer_meta, register_bytes
from src.pipeline.readers import SUPPORTED_FORMATS
from src.store import manifest

router = APIRouter()


class DownloadReq(BaseModel):
    codes: str            # 逗号分隔的 6 位代码
    year_min: int
    year_max: int
    channel: str = ""     # 指定首选渠道，空串按配置顺序


class ImportDirReq(BaseModel):
    directory: str


def _parse_codes(codes: str) -> list[str]:
    out = []
    for c in codes.replace("，", ",").split(","):
        c = c.strip()
        if not c:
            continue
        if not (c.isdigit() and len(c) == 6):
            raise HTTPException(400, f"股票代码须为 6 位数字：{c}")
        out.append(c)
    if not out:
        raise HTTPException(400, "至少一个股票代码")
    return out


@router.get("/collect/channels")
def channels():
    return {"channels": channel_names(), "formats": list(SUPPORTED_FORMATS)}


@router.post("/collect/download")
def download(req: DownloadReq):
    codes = _parse_codes(req.codes)
    if not (1990 <= req.year_min <= req.year_max <= 2030):
        raise HTTPException(400, "年份区间不合法")
    targets = [(c, y) for c in codes for y in range(req.year_min, req.year_max + 1)]
    job_id = jobs.start(download_batch, targets, req.channel, kind="download")
    return {"job_id": job_id}


@router.post("/collect/import")
async def upload_import(files: list[UploadFile] = File(...)):
    """上传导入：文件名可推断代码/年份的直接登记，推断失败的返回待补填列表。"""
    registered, pending = [], []
    for f in files:
        content = await f.read()
        stkcd, year = infer_meta(f.filename or "")
        if stkcd and year:
            row = register_bytes(f.filename, content, stkcd, year)
            registered.append(row)
        else:
            pending.append({"filename": f.filename, "size_kb": round(len(content) / 1024, 1)})
    return {"registered": registered, "pending": pending}


@router.post("/collect/import-confirm")
async def upload_import_confirm(files: list[UploadFile] = File(...),
                                stkcds: str = "", years: str = ""):
    """补填确认导入：与待补填文件同序传入 stkcds/years（逗号分隔）。"""
    s_list = [s.strip().zfill(6) for s in stkcds.split(",") if s.strip()]
    y_list = [int(y.strip()) for y in years.split(",") if y.strip()]
    if not (len(s_list) == len(y_list) == len(files)):
        raise HTTPException(400, "代码/年份与文件数量不一致")
    registered = []
    for f, s, y in zip(files, s_list, y_list):
        content = await f.read()
        registered.append(register_bytes(f.filename, content, s, y))
    return {"registered": registered}


@router.post("/collect/import-dir")
def import_dir(req: ImportDirReq):
    job_id = jobs.start(import_directory, req.directory, kind="import")
    return {"job_id": job_id}


@router.get("/collect/manifest")
def list_manifest():
    df = manifest.load()
    rows = df.to_dict("records") if len(df) else []
    return {"rows": rows, "stats": manifest.stats()}


@router.delete("/collect/report/{report_id}")
def remove_report(report_id: str):
    manifest.remove(report_id)
    return {"ok": True}


@router.get("/collect/job/{job_id}")
def job_status(job_id: str):
    return jobs.snapshot(job_id)
