# -*- coding: utf-8 -*-
"""年报文本 AI 披露识别平台：FastAPI + Jinja2 外壳。

唯一入口：python scripts/app.py（默认 http://127.0.0.1:8780）
主链路：年报获取 /collect、识别流程 /pipeline、结果可视化 /results；系统 /system 自检页。
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

if sys.platform == "win32":
    os.environ.setdefault("PYTHONUTF8", "1")
    os.environ.setdefault("PYTHONIOENCODING", "utf-8")

from dotenv import load_dotenv

load_dotenv(ROOT / ".env")

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
import uvicorn

from src.config import ensure_dirs
from src.web.api import router as api_router

ensure_dirs()

WEB_DIR = ROOT / "web"
templates = Jinja2Templates(directory=str(WEB_DIR / "templates"))

app = FastAPI(title="年报文本 AI 披露识别平台")
app.include_router(api_router, prefix="/api", tags=["api"])
app.mount("/static", StaticFiles(directory=str(WEB_DIR / "static")), name="static")


def _page(name: str):
    """页面渲染统一入口：active 用于左侧导航高亮。"""

    async def handler(request: Request):
        return templates.TemplateResponse(f"{name}.html", {"request": request, "active": name})

    return handler


@app.get("/", include_in_schema=False)
async def root():
    return RedirectResponse(url="/collect", status_code=302)


app.get("/collect", response_class=HTMLResponse)(_page("collect"))
app.get("/pipeline", response_class=HTMLResponse)(_page("pipeline"))
app.get("/results", response_class=HTMLResponse)(_page("results"))
app.get("/system", response_class=HTMLResponse)(_page("system"))


def main() -> None:
    uvicorn.run(app, host="127.0.0.1", port=8780, log_level="info")


if __name__ == "__main__":
    main()
